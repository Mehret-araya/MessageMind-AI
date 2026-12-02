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
    classify_with_retries,
    prepare_context,
    validate_evidence,
)


class DatasetValidationError(ValueError):
    pass


class ExpectedLabels(StrictModel):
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
    urgent_precision: float | None
    urgent_recall: float | None
    low_accuracy: float | None
    response_f1: float | None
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


async def evaluate_local_dataset(
    cases: tuple[EvaluationCase, ...],
    provider: ClassificationProvider,
    *,
    max_attempts: int = 3,
) -> EvaluationReport:
    if provider.provider_name != "local":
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
    urgent_true_positive = 0
    urgent_false_positive = 0
    urgent_false_negative = 0
    low_correct = 0
    response_true_positive = 0
    response_false_positive = 0
    response_false_negative = 0
    deadline_exact_matches = 0
    invented_deadline_count = 0

    try:
        for case in cases:
            started_at = asyncio.get_running_loop().time()
            result = await classify_with_retries(
                case.input,
                provider,
                max_attempts=max_attempts,
            )
            elapsed_ms = (asyncio.get_running_loop().time() - started_at) * 1000
            latencies.append(elapsed_ms)
            if isinstance(result, DeadLetter):
                failed_records += 1
                predicted_priority = None
                predicted_response = None
                deadline_matches = False
                invented_deadline_count += result.rejected_deadline_claims
            else:
                predicted_priority = result.priority
                predicted_response = result.response_requirement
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

            expected_urgent = case.expected.priority == Priority.URGENT
            predicted_urgent = predicted_priority == Priority.URGENT
            if expected_urgent and predicted_urgent:
                urgent_true_positive += 1
            elif predicted_urgent:
                urgent_false_positive += 1
            elif expected_urgent:
                urgent_false_negative += 1

            if predicted_priority is not None:
                low_correct += int(
                    (case.expected.priority == Priority.LOW)
                    == (predicted_priority == Priority.LOW)
                )

            expected_response = (
                case.expected.response_requirement == ResponseRequirement.REQUIRED
            )
            predicted_response_required = (
                predicted_response == ResponseRequirement.REQUIRED
            )
            if expected_response and predicted_response_required:
                response_true_positive += 1
            elif predicted_response_required:
                response_false_positive += 1
            elif expected_response:
                response_false_negative += 1

            deadline_exact_matches += int(deadline_matches)
    finally:
        stop_sampling.set()
        await sampler

    total = len(cases)
    urgent_precision_denominator = (
        urgent_true_positive + urgent_false_positive
    )
    urgent_recall_denominator = urgent_true_positive + urgent_false_negative
    response_precision_denominator = (
        response_true_positive + response_false_positive
    )
    response_recall_denominator = (
        response_true_positive + response_false_negative
    )
    response_precision = (
        response_true_positive / response_precision_denominator
        if response_precision_denominator
        else 0.0
    )
    response_recall = (
        response_true_positive / response_recall_denominator
        if response_recall_denominator
        else 0.0
    )
    response_f1_denominator = response_precision + response_recall
    latencies.sort()
    peak_rss = max(peak_samples) if peak_samples else None
    return EvaluationReport(
        dataset_records=total,
        failed_records=failed_records,
        urgent_precision=(
            urgent_true_positive / urgent_precision_denominator
            if urgent_precision_denominator
            else None
        ),
        urgent_recall=(
            urgent_true_positive / urgent_recall_denominator
            if urgent_recall_denominator
            else None
        ),
        low_accuracy=low_correct / total,
        response_f1=(
            2 * response_precision * response_recall / response_f1_denominator
            if response_f1_denominator
            else 0.0
        ),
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
        description="Evaluate the local MessageMind classifier on a frozen JSONL dataset."
    )
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--model-path", required=True)
    parser.add_argument("--max-attempts", type=int, default=3)
    args = parser.parse_args(arguments)

    try:
        cases = load_frozen_dataset(args.dataset, args.sha256)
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
