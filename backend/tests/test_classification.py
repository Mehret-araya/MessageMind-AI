import asyncio
from datetime import UTC, datetime, timedelta
import hashlib
import json
import logging
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from pydantic import ValidationError

from app.classification import (
    ActionCompletion,
    Classification,
    DeadlineType,
    DeadLetter,
    EvidenceSpan,
    InventedDeadlineError,
    MessageContext,
    ModelClassification,
    PreviousMessage,
    Priority,
    InvalidModelOutput,
    ProviderUnavailable,
    ProviderTransientError,
    ReadStatus,
    ResponseRequirement,
    ReviewFlag,
    TopicCategory,
    _parse_deadline,
    _parse_model_output,
    calculate_priority,
    classify_topic,
    classify_message,
    classify_with_retries,
    prepare_context,
    validate_evidence,
)
from app.classification_jobs import (
    ClassificationJob,
    claim_next_classification_job,
    load_message_context,
    persist_classification,
    persist_dead_letter,
)
from app.evaluation import (
    DatasetValidationError,
    EvaluationCase,
    ExpectedLabels,
    evaluate_local_dataset,
    load_frozen_dataset,
)
from app.local_model import LocalTransformersProvider


FIXED_NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


def make_context(
    body_text="",
    *,
    message_id=None,
    thread_id="thread-1",
    received_at=FIXED_NOW,
    is_unread=False,
    previous_messages=None,
    action_completion=None,
    labels=None,
    timezone_name="UTC",
):
    return MessageContext(
        message_id=message_id or str(uuid4()),
        thread_id=thread_id,
        sender_email="sender@example.test",
        subject="Synthetic unit-test message",
        body_text=body_text,
        received_at=received_at,
        is_unread=is_unread,
        gmail_labels=labels or [],
        timezone_name=timezone_name,
        previous_messages=previous_messages or [],
        existing_action_completion=action_completion,
    )


def model_output_for(context, *, priority=Priority.URGENT):
    text = context.body_text
    response_text = "Please reply"
    deadline_text = "within 20 hours"
    response_start = text.index(response_text)
    deadline_start = text.index(deadline_text)
    return ModelClassification(
        response_requirement=ResponseRequirement.REQUIRED,
        response_evidence=EvidenceSpan(
            message_id=context.message_id,
            start_char=response_start,
            end_char=response_start + len(response_text),
            quote=response_text,
        ),
        deadline_type=DeadlineType.EXPLICIT,
        deadline_evidence=EvidenceSpan(
            message_id=context.message_id,
            start_char=deadline_start,
            end_char=deadline_start + len(deadline_text),
            quote=deadline_text,
        ),
        action_required=True,
        action_evidence=EvidenceSpan(
            message_id=context.message_id,
            start_char=response_start,
            end_char=response_start + len(response_text),
            quote=response_text,
        ),
        priority_suggestion=priority,
        priority_evidence=EvidenceSpan(
            message_id=context.message_id,
            start_char=deadline_start,
            end_char=deadline_start + len(deadline_text),
            quote=deadline_text,
        ),
        confidence=0.93,
        review_flags=[],
    )


class StaticProvider:
    provider_name = "local"
    model_name = "synthetic-test-model"

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    async def generate(self, prompt, json_schema):
        self.calls.append((prompt, json_schema))
        value = self.outputs.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


class ClassificationRuleTests(unittest.TestCase):
    def test_topic_classes_are_separate_from_action_and_priority(self):
        examples = (
            ("Scholarship application", TopicCategory.SCHOLARSHIP_OPPORTUNITY),
            ("Internship interview invitation", TopicCategory.INTERNSHIP_JOB),
            ("Course registration", TopicCategory.UNIVERSITY_EDUCATION),
            ("Dinner invitation", TopicCategory.PERSONAL),
            ("Weekly newsletter", TopicCategory.NEWSLETTER_PROMOTION),
            ("Security alert: new device sign-in", TopicCategory.SECURITY_ALERT),
        )
        for subject, expected_topic in examples:
            with self.subTest(subject=subject):
                context = make_context("A fictional note without an action.")
                context = context.model_copy(update={"subject": subject})
                self.assertEqual(classify_topic(context), expected_topic)
                result = asyncio.run(classify_message(context, None))
                self.assertEqual(result.response_requirement, ResponseRequirement.UNCLEAR)
                self.assertEqual(result.priority, Priority.LOW)

    def test_topic_classifier_does_not_use_quoted_only_evidence(self):
        context = make_context("> Scholarship application deadline is Friday.\nA short note.")
        context = context.model_copy(update={"subject": "A short note"})
        self.assertEqual(classify_topic(context), TopicCategory.UNCLEAR)

    def test_topic_classifier_uses_unclear_for_conflicting_topics(self):
        context = make_context(
            "A fictional university class schedule is included in this weekly newsletter."
        )
        self.assertEqual(classify_topic(context), TopicCategory.UNCLEAR)

    def test_explicit_reply_request_is_classified_without_a_model(self):
        context = make_context(
            "Please reply to confirm.",
            is_unread=True,
        )
        result = asyncio.run(classify_message(context, None))
        self.assertEqual(result.provider, "rules")
        self.assertEqual(result.response_requirement, ResponseRequirement.REQUIRED)
        self.assertEqual(result.action_completion, ActionCompletion.OPEN)
        self.assertEqual(result.priority, Priority.NORMAL)
        self.assertEqual(result.read_status, ReadStatus.UNREAD)
        self.assertTrue(validate_evidence(result.response_evidence, prepare_context(context)))

    def test_unsubscribe_promotion_without_action_is_low(self):
        context = make_context(
            "Weekly updates. Click here to unsubscribe.",
            labels=["CATEGORY_PROMOTIONS"],
        )
        result = asyncio.run(classify_message(context, None))
        self.assertEqual(result.priority, Priority.LOW)
        self.assertEqual(result.response_requirement, ResponseRequirement.NOT_REQUIRED)
        self.assertEqual(result.action_completion, ActionCompletion.NOT_APPLICABLE)

    def test_unread_status_does_not_change_priority(self):
        read = make_context("Please reply to confirm.", is_unread=False)
        unread = make_context("Please reply to confirm.", is_unread=True)
        read_result = asyncio.run(classify_message(read, None))
        unread_result = asyncio.run(classify_message(unread, None))
        self.assertEqual(read_result.priority, unread_result.priority)
        self.assertEqual(read_result.read_status, ReadStatus.READ)
        self.assertEqual(unread_result.read_status, ReadStatus.UNREAD)

    def test_done_state_suppresses_priority_but_replied_does_not(self):
        arguments = {
            "now": FIXED_NOW,
            "deadline_at": FIXED_NOW + timedelta(hours=12),
            "deadline_type": DeadlineType.EXPLICIT,
            "response_requirement": ResponseRequirement.REQUIRED,
            "action_required": True,
        }
        self.assertEqual(
            calculate_priority(
                **arguments,
                action_completion=ActionCompletion.DONE,
            ),
            Priority.LOW,
        )
        self.assertEqual(
            calculate_priority(
                **arguments,
                action_completion=ActionCompletion.REPLIED,
            ),
            Priority.URGENT,
        )

    def test_urgency_deadline_thresholds_are_24_and_72_hours(self):
        base = {
            "now": FIXED_NOW,
            "deadline_type": DeadlineType.EXPLICIT,
            "response_requirement": ResponseRequirement.REQUIRED,
            "action_required": True,
            "action_completion": ActionCompletion.OPEN,
        }
        self.assertEqual(
            calculate_priority(
                **base,
                deadline_at=FIXED_NOW + timedelta(hours=24),
            ),
            Priority.URGENT,
        )
        self.assertEqual(
            calculate_priority(
                **base,
                deadline_at=FIXED_NOW + timedelta(hours=24, seconds=1),
            ),
            Priority.NORMAL,
        )
        self.assertEqual(
            calculate_priority(
                **base,
                deadline_at=FIXED_NOW + timedelta(hours=72),
            ),
            Priority.NORMAL,
        )
        self.assertEqual(
            calculate_priority(
                **base,
                deadline_at=FIXED_NOW + timedelta(days=14),
            ),
            Priority.NORMAL,
        )
        self.assertEqual(
            calculate_priority(
                **{
                    **base,
                    "deadline_type": DeadlineType.DATE_ONLY,
                    "action_required": False,
                    "response_requirement": ResponseRequirement.NOT_REQUIRED,
                },
                deadline_at=FIXED_NOW + timedelta(hours=72),
            ),
            Priority.NORMAL,
        )
        self.assertEqual(
            calculate_priority(
                **{
                    **base,
                    "deadline_type": DeadlineType.DATE_ONLY,
                    "action_required": False,
                    "response_requirement": ResponseRequirement.NOT_REQUIRED,
                },
                deadline_at=FIXED_NOW + timedelta(hours=73),
            ),
            Priority.LOW,
        )

    def test_context_rejects_cross_thread_future_and_excess_messages(self):
        prior = PreviousMessage(
            message_id="prior",
            thread_id="other-thread",
            received_at=FIXED_NOW - timedelta(minutes=1),
        )
        with self.assertRaises(ValidationError):
            make_context("target", previous_messages=[prior])
        future = PreviousMessage(
            message_id="future",
            thread_id="thread-1",
            received_at=FIXED_NOW + timedelta(minutes=1),
        )
        with self.assertRaises(ValidationError):
            make_context("target", previous_messages=[future])
        too_many = [
            PreviousMessage(
                message_id=f"prior-{index}",
                thread_id="thread-1",
                received_at=FIXED_NOW - timedelta(minutes=index + 1),
            )
            for index in range(6)
        ]
        with self.assertRaises(ValidationError):
            make_context("target", previous_messages=too_many)


class QuotedTextAndDateTests(unittest.TestCase):
    def test_quoted_text_is_context_but_never_validated_as_evidence(self):
        context = make_context(
            "Thanks for the update.\n"
            "On Monday, someone wrote:\n"
            "Please reply by tomorrow.\n"
        )
        prepared = prepare_context(context)
        self.assertIn("Thanks for the update", prepared[0].unquoted_text)
        self.assertNotIn("Please reply", prepared[0].unquoted_text)
        self.assertIn("Please reply", prepared[0].quoted_context)
        quoted_evidence = EvidenceSpan(
            message_id=context.message_id,
            start_char=0,
            end_char=len("Please reply"),
            quote="Please reply",
        )
        self.assertFalse(validate_evidence(quoted_evidence, prepared))

    def test_prior_message_evidence_is_supported_and_capped_at_five(self):
        previous = [
            PreviousMessage(
                message_id=f"prior-{index}",
                thread_id="thread-1",
                body_text=f"Earlier context {index}",
                received_at=FIXED_NOW - timedelta(minutes=index + 1),
            )
            for index in range(5)
        ]
        context = make_context("Current message.", previous_messages=previous)
        prepared = prepare_context(context)
        self.assertEqual(len(prepared), 6)
        source = prepared[1]
        evidence = EvidenceSpan(
            message_id=source.message_id,
            start_char=0,
            end_char=len("Earlier context 0"),
            quote="Earlier context 0",
        )
        self.assertTrue(validate_evidence(evidence, prepared))

    def test_relative_dates_use_source_timestamp_and_timezone(self):
        received_at = datetime(2026, 12, 2, 23, 30, tzinfo=UTC)
        result, flags = _parse_deadline(
            "Please finish tomorrow.",
            received_at,
            "America/Los_Angeles",
        )
        self.assertEqual(result.date().isoformat(), "2026-12-03")
        self.assertEqual(result.hour, 23)
        self.assertEqual(result.utcoffset(), timedelta(hours=-8))
        self.assertEqual(flags, set())

    def test_relative_hours_are_elapsed_time_and_weekday_ambiguity_is_flagged(self):
        result, flags = _parse_deadline(
            "within 24 hours",
            FIXED_NOW,
            "UTC",
        )
        self.assertEqual(result, FIXED_NOW + timedelta(hours=24))
        self.assertEqual(flags, set())
        same_weekday = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
        result, flags = _parse_deadline("by Friday", same_weekday, "UTC")
        self.assertIsNone(result)
        self.assertIn(ReviewFlag.AMBIGUOUS_DEADLINE, flags)


class StructuredClassificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_provider_receives_strict_schema_without_read_state(self):
        context = make_context(
            "Please reply within 20 hours.",
            is_unread=True,
        )
        provider = StaticProvider([model_output_for(context).model_dump_json()])
        result = await classify_message(context, provider)
        self.assertEqual(result.priority, Priority.URGENT)
        self.assertEqual(result.read_status, ReadStatus.UNREAD)
        self.assertEqual(result.provider, "local")
        self.assertTrue(provider.calls)
        prompt = provider.calls[0][0]
        self.assertIn("quoted_text_context_not_evidence", prompt)
        self.assertNotIn('"is_unread"', prompt)

    def test_schema_rejects_extra_fields_and_duplicate_json_keys(self):
        context = make_context("Please reply within 20 hours.")
        output = json.loads(model_output_for(context).model_dump_json())
        output["read_status"] = "Unread"
        with self.assertRaises(ValidationError):
            ModelClassification.model_validate(output)
        with self.assertRaises(InvalidModelOutput):
            _parse_model_output('{"priority_suggestion":"LOW","priority_suggestion":"URGENT"}')

    async def test_invalid_evidence_is_retried_then_dead_lettered_without_content_logs(self):
        context = make_context("Please reply within 20 hours.")
        output = model_output_for(context).model_dump(mode="json")
        evidence = output["deadline_evidence"]
        evidence["quote"] = "fabricated deadline"
        provider = StaticProvider(
            [json.dumps(output), json.dumps(output), json.dumps(output)]
        )

        async def no_wait(_):
            return None

        with self.assertLogs("uvicorn.error", level="WARNING") as logs:
            result = await classify_with_retries(
                context,
                provider,
                max_attempts=3,
                sleep=no_wait,
            )
        self.assertIsInstance(result, DeadLetter)
        self.assertEqual(result.attempts, 3)
        self.assertEqual(result.error_type, "InventedDeadlineError")
        self.assertEqual(result.rejected_deadline_claims, 3)
        self.assertEqual(len(provider.calls), 3)
        log_text = "\n".join(logs.output)
        self.assertNotIn(context.body_text, log_text)
        self.assertNotIn("fabricated deadline", log_text)

    async def test_transient_provider_failure_retries_then_succeeds(self):
        context = make_context("Please reply within 20 hours.")
        provider = StaticProvider(
            [
                ProviderTransientError("private message content"),
                model_output_for(context).model_dump_json(),
            ]
        )

        async def no_wait(_):
            return None

        result = await classify_with_retries(
            context,
            provider,
            max_attempts=2,
            sleep=no_wait,
        )
        self.assertIsInstance(result, Classification)
        self.assertEqual(len(provider.calls), 2)

    async def test_missing_local_provider_uses_review_fallback_without_external_call(self):
        context = make_context("This case requires interpretation.")
        result = await classify_with_retries(context, None)
        self.assertIsInstance(result, Classification)
        self.assertEqual(result.provider, "rules")
        self.assertEqual(result.model_name, "rules-fallback-v1")
        self.assertEqual(result.response_requirement, ResponseRequirement.UNCLEAR)
        self.assertEqual(result.action_completion, ActionCompletion.OPEN)
        self.assertEqual(result.priority, Priority.LOW)
        self.assertIn(ReviewFlag.MODEL_UNAVAILABLE, result.review_flags)
        self.assertTrue(result.suspicious_for_review)

    def test_local_model_never_downloads_a_missing_model(self):
        with self.assertRaises(ProviderUnavailable):
            LocalTransformersProvider(Path("missing-local-model-directory"))


class EvaluationTests(unittest.IsolatedAsyncioTestCase):
    def test_frozen_dataset_requires_matching_checksum_and_schema(self):
        case = EvaluationCase(
            input=make_context("FYI, no action required."),
            expected=ExpectedLabels(
                priority=Priority.LOW,
                response_requirement=ResponseRequirement.NOT_REQUIRED,
                deadline_type=DeadlineType.NONE,
                deadline_at=None,
            ),
        )
        content = (case.model_dump_json() + "\n").encode("utf-8")
        digest = hashlib.sha256(content).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frozen.jsonl"
            path.write_bytes(content)
            self.assertEqual(len(load_frozen_dataset(path, digest)), 1)
            with self.assertRaises(DatasetValidationError):
                load_frozen_dataset(path, "0" * 64)

    async def test_frozen_synthetic_benchmark_checks_checksum_and_reports_metrics(self):
        root = Path(__file__).resolve().parents[1] / "evaluation"
        dataset = root / "synthetic_classification_v1.jsonl"
        checksum = (root / "synthetic_classification_v1.sha256").read_text().strip()
        cases = load_frozen_dataset(dataset, checksum)
        self.assertEqual(len(cases), 13)
        self.assertEqual(
            {case.expected.topic_category for case in cases},
            set(TopicCategory),
        )

        report = await evaluate_local_dataset(cases, None)

        self.assertEqual(report.topic_accuracy, 1.0)
        self.assertEqual(report.topic_macro_f1, 1.0)
        self.assertAlmostEqual(report.priority_accuracy, 7 / 13)
        self.assertAlmostEqual(report.response_accuracy, 2 / 13)
        self.assertAlmostEqual(report.deadline_detection_accuracy, 7 / 13)
        self.assertAlmostEqual(report.deadline_exact_match_accuracy, 7 / 13)
        self.assertEqual(report.urgent_f1, 0.0)
        self.assertEqual(report.response_f1, 0.0)
        self.assertEqual(report.deadline_f1, 0.0)
        self.assertEqual(report.dataset_records, 13)
        self.assertEqual(report.failed_records, 0)
        self.assertIsNotNone(report.urgent_f1)
        self.assertIsNotNone(report.response_f1)
        self.assertIsNotNone(report.deadline_f1)
        self.assertIsNotNone(report.deadline_detection_accuracy)

    async def test_metrics_runner_reports_all_required_fields(self):
        urgent_context = make_context("Please reply within 20 hours.")
        expected_deadline, _ = _parse_deadline(
            "within 20 hours",
            urgent_context.received_at,
            urgent_context.timezone_name,
        )
        cases = (
            EvaluationCase(
                input=make_context("FYI, no action required."),
                expected=ExpectedLabels(
                    priority=Priority.LOW,
                    response_requirement=ResponseRequirement.NOT_REQUIRED,
                    deadline_type=DeadlineType.NONE,
                    deadline_at=None,
                ),
            ),
            EvaluationCase(
                input=make_context("Please reply to confirm."),
                expected=ExpectedLabels(
                    priority=Priority.NORMAL,
                    response_requirement=ResponseRequirement.REQUIRED,
                    deadline_type=DeadlineType.NONE,
                    deadline_at=None,
                ),
            ),
            EvaluationCase(
                input=urgent_context,
                expected=ExpectedLabels(
                    priority=Priority.URGENT,
                    response_requirement=ResponseRequirement.REQUIRED,
                    deadline_type=DeadlineType.EXPLICIT,
                    deadline_at=expected_deadline,
                ),
            ),
        )
        report = await evaluate_local_dataset(
            cases,
            StaticProvider([model_output_for(urgent_context).model_dump_json()]),
        )
        self.assertEqual(report.dataset_records, 3)
        self.assertEqual(report.urgent_precision, 1.0)
        self.assertEqual(report.urgent_recall, 1.0)
        self.assertEqual(report.low_accuracy, 1.0)
        self.assertEqual(report.response_f1, 1.0)
        self.assertEqual(report.deadline_exact_match_accuracy, 1.0)
        self.assertEqual(report.topic_accuracy, 1.0)
        self.assertEqual(report.priority_accuracy, 1.0)
        self.assertEqual(report.response_accuracy, 1.0)
        self.assertEqual(report.deadline_detection_accuracy, 1.0)
        self.assertEqual(report.invented_deadline_count, 0)
        self.assertIsNotNone(report.mean_latency_ms)
        self.assertIsNotNone(report.median_latency_ms)
        self.assertIsNotNone(report.p95_latency_ms)

    async def test_metrics_runner_rejects_non_local_provider(self):
        cases = (
            EvaluationCase(
                input=make_context("FYI, no action required."),
                expected=ExpectedLabels(
                    priority=Priority.LOW,
                    response_requirement=ResponseRequirement.NOT_REQUIRED,
                    deadline_type=DeadlineType.NONE,
                    deadline_at=None,
                ),
            ),
        )
        provider = StaticProvider([])
        provider.provider_name = "external"
        with self.assertRaises(ValueError):
            await evaluate_local_dataset(cases, provider)


class ClassificationJobTests(unittest.IsolatedAsyncioTestCase):
    class Result:
        def __init__(self, row=None):
            self.row = row

        def mappings(self):
            return self

        def first(self):
            return self.row

    class Session:
        def __init__(self, row=None):
            self.row = row
            self.calls = []
            self.commits = 0
            self.rollbacks = 0

        async def execute(self, statement, parameters=None):
            self.calls.append((str(statement), parameters))
            return ClassificationJobTests.Result(self.row)

        async def commit(self):
            self.commits += 1

        async def rollback(self):
            self.rollbacks += 1

    async def test_claim_uses_skip_locked_and_returns_bounded_job(self):
        session = self.Session(
            {
                "id": uuid4(),
                "payload": {"message_id": str(uuid4())},
                "attempts": 1,
                "max_attempts": 3,
            }
        )
        job = await claim_next_classification_job(session, "worker-test")
        self.assertIsNotNone(job)
        self.assertEqual(job.attempts, 1)
        self.assertEqual(job.max_attempts, 3)
        self.assertIn("FOR UPDATE SKIP LOCKED", session.calls[0][0])
        self.assertEqual(session.commits, 1)

    async def test_message_loader_uses_same_thread_and_only_five_prior_messages(self):
        message_id = str(uuid4())
        thread_id = str(uuid4())
        target = {
            "message_id": message_id,
            "thread_id": thread_id,
            "sender_email": "sender@example.test",
            "subject": "Synthetic target",
            "body_text": "Current text",
            "received_at": FIXED_NOW,
            "is_unread": True,
            "is_sent_by_user": False,
            "gmail_labels": [],
            "completion_status": None,
        }
        prior_rows = [
            {
                "message_id": str(uuid4()),
                "thread_id": thread_id,
                "sender_email": "prior@example.test",
                "subject": "Prior",
                "body_text": "Earlier text",
                "received_at": FIXED_NOW - timedelta(minutes=index + 1),
                "is_sent_by_user": index == 0,
            }
            for index in range(5)
        ]

        class Rows(ClassificationJobTests.Result):
            def __init__(self, rows):
                self.rows = rows

            def all(self):
                return self.rows

        class LoaderSession:
            def __init__(self):
                self.calls = []

            async def execute(self, statement, parameters=None):
                sql = str(statement)
                self.calls.append((sql, parameters))
                if "FROM gmail_messages AS message" in sql:
                    return ClassificationJobTests.Result(target)
                return Rows(prior_rows)

        session = LoaderSession()

        class SessionContext:
            async def __aenter__(self):
                return session

            async def __aexit__(self, exc_type, exc_value, traceback):
                return False

        class SessionFactory:
            def __call__(self):
                return SessionContext()

        context = await load_message_context(
            SessionFactory(),
            message_id,
            timezone_name="UTC",
        )
        self.assertEqual(len(context.previous_messages), 5)
        self.assertTrue(context.is_unread)
        self.assertEqual(
            str(session.calls[1][1]["thread_id"]),
            thread_id,
        )
        self.assertIn("LIMIT 5", session.calls[1][0])

    async def test_persistence_writes_validated_fields_and_dead_letter_is_sanitized(self):
        message_id = str(uuid4())
        context = make_context(
            "Please reply to confirm.",
            message_id=message_id,
        )
        from app.classification import classify_message

        classification = await classify_message(context, None)
        session = self.Session()
        await persist_classification(session, classification)
        analysis_sql, parameters = session.calls[0]
        self.assertIn("INSERT INTO message_analysis", analysis_sql)
        self.assertEqual(parameters["priority"], "NORMAL")
        self.assertEqual(parameters["action_required"], True)
        self.assertNotIn("Please reply to confirm.", repr(parameters))

        failure_session = self.Session()
        dead_letter = DeadLetter(
            message_id=message_id,
            attempts=3,
            error_type="InvalidModelOutput",
        )
        await persist_dead_letter(
            failure_session,
            str(uuid4()),
            dead_letter,
        )
        error_sql, error_parameters = failure_session.calls[1]
        self.assertIn("processing_errors", error_sql)
        self.assertEqual(
            error_parameters["error_type"],
            "InvalidModelOutput",
        )
        self.assertNotIn("email body", repr(error_parameters))

    def test_migration_005_adds_result_fields_without_applying_schema(self):
        migration_path = (
            Path(__file__).parents[2]
            / "database"
            / "migrations"
            / "005_classification_results.sql"
        )
        migration = migration_path.read_text(encoding="utf-8")
        self.assertIn("ADD COLUMN priority TEXT", migration)
        self.assertIn("ADD COLUMN action_required BOOLEAN", migration)
        self.assertIn("ADD COLUMN response_evidence_message_id UUID", migration)
        self.assertIn("uq_background_jobs_active_classification_message", migration)
        self.assertNotIn("DROP TABLE", migration.upper())


if __name__ == "__main__":
    unittest.main()
