import argparse
import asyncio
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
import hashlib
import json
import math
from pathlib import Path
import statistics

from pydantic import ValidationError, model_validator

from .classification import (
    Classification,
    ClassificationProvider,
    DeadlineType,
    DeadLetter,
    MessageContext,
    Priority,
    ProviderUnavailable,
    ResponseRequirement,
    StrictModel,
    TopicCategory,
    classify_topic,
    classify_with_retries,
    prepare_context,
    validate_evidence,
)


class DatasetValidationError(ValueError):
    pass


class ExpectedLabels(StrictModel):
    topic_category: TopicCategory = TopicCategory.UNCLEAR
    priority: Priority
    response_requirement: ResponseRequirement
    deadline_type: DeadlineType
    deadline_at: datetime | None

    @model_validator(mode="after")
    def require_aware_deadline(self):
        if (
            self.deadline_at is not None
            and (
                self.deadline_at.tzinfo is None
                or self.deadline_at.utcoffset() is None
            )
        ):
            raise ValueError("expected deadline must be timezone-aware")
        return self


class EvaluationCase(StrictModel):
    input: MessageContext
    expected: ExpectedLabels


@dataclass(frozen=True)
class EvaluationReport:
    dataset_records: int
    failed_records: int
    topic_accuracy: float
    topic_macro_precision: float
    topic_macro_recall: float
    topic_macro_f1: float
    priority_accuracy: float
    urgent_precision: float | None
    urgent_recall: float | None
    urgent_f1: float | None
    low_accuracy: float | None
    response_accuracy: float
    response_precision: float | None
    response_recall: float | None
    response_f1: float | None
    deadline_detection_accuracy: float
    deadline_precision: float | None
    deadline_recall: float | None
    deadline_f1: float | None
    deadline_exact_match_accuracy: float | None
    invented_deadline_count: int
    mean_latency_ms: float | None
    median_latency_ms: float | None
    p95_latency_ms: float | None
    rss_before_bytes: int | None
    peak_rss_bytes: int | None
    peak_inference_rss_delta_bytes: int | None


def load_frozen_dataset(
    path: str | Path,
    expected_sha256: str,
) -> tuple[EvaluationCase, ...]:
    dataset_path = Path(path)
    if not re_full_sha256(expected_sha256):
        raise DatasetValidationError("expected SHA-256 must be 64 hexadecimal characters")
    try:
        content = dataset_path.read_bytes()
    except OSError:
        raise DatasetValidationError("frozen dataset could not be read") from None
    actual_sha256 = hashlib.sha256(content).hexdigest()
    if actual_sha256 != expected_sha256.lower():
        raise DatasetValidationError("frozen dataset checksum does not match")
    if not content:
        raise DatasetValidationError("frozen dataset is empty")

    cases = []
    seen_message_ids = set()
    for line_number, line in enumerate(content.splitlines(), start=1):
        if not line.strip():
            raise DatasetValidationError(
                f"frozen dataset contains an empty record at line {line_number}"
            )
        try:
            case = EvaluationCase.model_validate_json(line, strict=True)
        except ValidationError:
            raise DatasetValidationError(
                f"frozen dataset record {line_number} failed schema validation"
            ) from None
        message_id = case.input.message_id
        if message_id in seen_message_ids:
            raise DatasetValidationError(
                f"frozen dataset contains a duplicate target at line {line_number}"
            )
        seen_message_ids.add(message_id)
        cases.append(case)
    if not cases:
        raise DatasetValidationError("frozen dataset contains no records")
    return tuple(cases)


def re_full_sha256(value: str) -> bool:
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(character in "0123456789abcdefABCDEF" for character in value)
    )


def _deadline_exact_match(
    expected: ExpectedLabels,
    predicted: Classification,
) -> bool:
    if expected.deadline_type != predicted.deadline_type:
        return False
    if expected.deadline_at is None or predicted.deadline_at is None:
        return expected.deadline_at is None and predicted.deadline_at is None
    return (
        expected.deadline_at.astimezone(UTC)
        == predicted.deadline_at.astimezone(UTC)
    )


def _rss_bytes() -> int | None:
    try:
        import psutil
    except ImportError:
        return None
    return int(psutil.Process().memory_info().rss)


def _binary_scores(
    expected,
    predicted,
    positive_label,
) -> tuple[float | None, float | None, float | None]:
    true_positive = sum(
        expected_value == positive_label and predicted_value == positive_label
        for expected_value, predicted_value in zip(expected, predicted)
    )
    false_positive = sum(
        expected_value != positive_label and predicted_value == positive_label
        for expected_value, predicted_value in zip(expected, predicted)
    )
    false_negative = sum(
        expected_value == positive_label and predicted_value != positive_label
        for expected_value, predicted_value in zip(expected, predicted)
    )
    precision_denominator = true_positive + false_positive
    recall_denominator = true_positive + false_negative
    precision = (
        true_positive / precision_denominator if precision_denominator else None
    )
    recall = true_positive / recall_denominator if recall_denominator else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall
        else 0.0 if precision is not None or recall is not None else None
    )
    return precision, recall, f1


def _macro_scores(expected, predicted, labels) -> tuple[float, float, float]:
    scores = [_binary_scores(expected, predicted, label) for label in labels]
    return tuple(
        statistics.mean(score[index] or 0.0 for score in scores)
        for index in range(3)
    )
async def evaluate_local_dataset(
    cases: tuple[EvaluationCase, ...],
    provider: ClassificationProvider | None,
    *,
    max_attempts: int = 3,
) -> EvaluationReport:
    if provider is not None and provider.provider_name != "local":
        raise ValueError("the Phase 3 benchmark accepts local providers only")
    if not cases:
        raise ValueError("evaluation dataset must contain at least one record")

    rss_before = _rss_bytes()
    peak_samples = [rss_before] if rss_before is not None else []
    stop_sampling = asyncio.Event()

    async def sample_memory():
        while not stop_sampling.is_set():
            sample = _rss_bytes()
            if sample is not None:
                peak_samples.append(sample)
            try:
                await asyncio.wait_for(stop_sampling.wait(), timeout=0.05)
            except TimeoutError:
                continue

    sampler = asyncio.create_task(sample_memory())
    latencies = []
    failed_records = 0
    low_correct = 0
    deadline_exact_matches = 0
    topic_expected = []
    topic_predicted = []
    priority_expected = []
    priority_predicted = []
    response_expected = []
    response_predicted = []
    deadline_expected = []
    deadline_predicted = []
    invented_deadline_count = 0

    try:
        for case in cases:
            topic_expected.append(case.expected.topic_category)
            topic_predicted.append(classify_topic(case.input))
            priority_expected.append(case.expected.priority)
            response_expected.append(case.expected.response_requirement)
            deadline_expected.append(case.expected.deadline_type != DeadlineType.NONE)
            started_at = asyncio.get_running_loop().time()
            result = await classify_with_retries(
                case.input,
                provider,
                max_attempts=max_attempts,
                evaluation_time=case.input.received_at,
            )
            elapsed_ms = (asyncio.get_running_loop().time() - started_at) * 1000
            latencies.append(elapsed_ms)
            if isinstance(result, DeadLetter):
                failed_records += 1
                predicted_priority = None
                predicted_response = None
                predicted_deadline = False
                deadline_matches = False
                invented_deadline_count += result.rejected_deadline_claims
            else:
                predicted_priority = result.priority
                predicted_response = result.response_requirement
                predicted_deadline = result.deadline_type != DeadlineType.NONE
                deadline_matches = _deadline_exact_match(case.expected, result)
                invented_deadline_count += result.rejected_deadline_claims
                if (
                    result.deadline_type != DeadlineType.NONE
                    and not validate_evidence(
                        result.deadline_evidence,
                        prepare_context(case.input),
                    )
                ):
                    invented_deadline_count += 1

            priority_predicted.append(predicted_priority)
            response_predicted.append(predicted_response)
            deadline_predicted.append(predicted_deadline)
            if predicted_priority is not None:
                low_correct += int(
                    (case.expected.priority == Priority.LOW)
                    == (predicted_priority == Priority.LOW)
                )

            deadline_exact_matches += int(deadline_matches)
    finally:
        stop_sampling.set()
        await sampler

    total = len(cases)
    topic_precision, topic_recall, topic_f1 = _macro_scores(
        topic_expected,
        topic_predicted,
        set(topic_expected) | set(topic_predicted),
    )
    urgent_precision, urgent_recall, urgent_f1 = _binary_scores(
        priority_expected,
        priority_predicted,
        Priority.URGENT,
    )
    response_precision, response_recall, response_f1 = _binary_scores(
        response_expected,
        response_predicted,
        ResponseRequirement.REQUIRED,
    )
    deadline_precision, deadline_recall, deadline_f1 = _binary_scores(
        deadline_expected,
        deadline_predicted,
        True,
    )
    priority_accuracy = sum(
        expected == predicted
        for expected, predicted in zip(priority_expected, priority_predicted)
    ) / total
    response_accuracy = sum(
        expected == predicted
        for expected, predicted in zip(response_expected, response_predicted)
    ) / total
    deadline_detection_accuracy = sum(
        expected == predicted
        for expected, predicted in zip(deadline_expected, deadline_predicted)
    ) / total
    latencies.sort()
    peak_rss = max(peak_samples) if peak_samples else None
    return EvaluationReport(
        dataset_records=total,
        failed_records=failed_records,
        topic_accuracy=sum(
            expected == predicted
            for expected, predicted in zip(topic_expected, topic_predicted)
        ) / total,
        topic_macro_precision=topic_precision,
        topic_macro_recall=topic_recall,
        topic_macro_f1=topic_f1,
        priority_accuracy=priority_accuracy,
        urgent_precision=urgent_precision,
        urgent_recall=urgent_recall,
        urgent_f1=urgent_f1,
        low_accuracy=low_correct / total,
        response_accuracy=response_accuracy,
        response_precision=response_precision,
        response_recall=response_recall,
        response_f1=response_f1,
        deadline_detection_accuracy=deadline_detection_accuracy,
        deadline_precision=deadline_precision,
        deadline_recall=deadline_recall,
        deadline_f1=deadline_f1,
        deadline_exact_match_accuracy=deadline_exact_matches / total,
        invented_deadline_count=invented_deadline_count,
        mean_latency_ms=statistics.mean(latencies) if latencies else None,
        median_latency_ms=statistics.median(latencies) if latencies else None,
        p95_latency_ms=latencies[max(0, math.ceil(len(latencies) * 0.95) - 1)]
        if latencies
        else None,
        rss_before_bytes=rss_before,
        peak_rss_bytes=peak_rss,
        peak_inference_rss_delta_bytes=(
            max(0, peak_rss - rss_before)
            if peak_rss is not None and rss_before is not None
            else None
        ),
    )


async def _run_cli(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate MessageMind classification on a frozen JSONL dataset."
    )
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--sha256", required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--model-path", help="existing local model directory; never downloaded")
    mode.add_argument("--rules-only", action="store_true")
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args(arguments)

    try:
        cases = load_frozen_dataset(args.dataset, args.sha256)
        provider = None
        if args.model_path:
            from .local_model import LocalTransformersProvider

            provider = LocalTransformersProvider(args.model_path)
        report = await evaluate_local_dataset(
            cases,
            provider,
            max_attempts=args.max_attempts,
        )
    except (DatasetValidationError, ProviderUnavailable, ValueError):
        print("Evaluation stopped: frozen dataset or benchmark configuration is invalid.")
        return 2

    print(json.dumps(asdict(report), sort_keys=True))
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(_run_cli()))


if __name__ == "__main__":
    main()
