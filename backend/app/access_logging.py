import logging


class QueryStringRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != "uvicorn.access":
            return True

        args = record.args
        if (
            isinstance(args, tuple)
            and len(args) >= 3
            and isinstance(args[2], str)
        ):
            request_path = args[2]
            record.args = (
                *args[:2],
                request_path.split("?", 1)[0],
                *args[3:],
            )
        return True


def install_uvicorn_access_log_filter() -> None:
    access_logger = logging.getLogger("uvicorn.access")
    if not any(
        isinstance(log_filter, QueryStringRedactingFilter)
        for log_filter in access_logger.filters
    ):
        access_logger.addFilter(QueryStringRedactingFilter())
