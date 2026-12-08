from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys

from transcodage.config.settings import PipelineConfig

_ROOT_LOGGER_NAME = "transcodage"
_LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class LoggingConfigurator:
    """Configure de manière centralisée les logs console (stderr) et fichier rotatif."""

    @staticmethod
    def get_logger(name: str = _ROOT_LOGGER_NAME) -> logging.Logger:
        """Retourne un logger rattaché à l'espace de noms transcodage."""
        return logging.getLogger(name)

    @classmethod
    def configure(
        cls,
        config: PipelineConfig,
        log_filename: str = "transcodage.log",
    ) -> logging.Logger:
        """Configure les handlers du logger racine transcodage selon PipelineConfig."""
        logger = logging.getLogger(_ROOT_LOGGER_NAME)
        cls.reset()

        level = getattr(logging, config.log_level.upper(), logging.INFO)
        logger.setLevel(level)
        logger.propagate = False

        formatter = logging.Formatter(fmt=_LOG_FORMAT, datefmt=_DATE_FORMAT)

        if config.log_to_console:
            console_handler = logging.StreamHandler(stream=sys.stderr)
            console_handler.setLevel(level)
            console_handler.setFormatter(formatter)
            logger.addHandler(console_handler)

        if config.log_to_file:
            log_dir = Path(config.default_logs_dir)
            log_dir.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                filename=log_dir / log_filename,
                maxBytes=config.log_max_bytes,
                backupCount=config.log_backup_count,
                encoding="utf-8",
            )
            file_handler.setLevel(level)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)

        return logger

    @staticmethod
    def reset() -> None:
        """Ferme et détache tous les handlers actifs du logger racine transcodage."""
        logger = logging.getLogger(_ROOT_LOGGER_NAME)
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
