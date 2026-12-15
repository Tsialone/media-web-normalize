"""Domain business exceptions for the transcoding pipeline."""


class TranscodeError(Exception):
    """Base exception for all pipeline errors."""


class InvalidMediaError(TranscodeError):
    """Raised when the input file is not a valid or usable media file."""


class CorruptedMediaError(TranscodeError):
    """Raised when a media stream is corrupted, truncated, or undecodable."""


class MediaSplitError(TranscodeError):
    """Raised when splitting a video into segments fails."""


class CommandTimeoutError(TranscodeError):
    """Raised when an ffmpeg/ffprobe subprocess exceeds its timeout."""


class ResourceLimitError(TranscodeError):
    """Raised when a media file exceeds configured resource limits."""
