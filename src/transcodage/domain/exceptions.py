"""Exceptions métier du domaine de transcodage."""


class TranscodeError(Exception):
    """Exception de base pour toutes les erreurs du pipeline."""


class InvalidMediaError(TranscodeError):
    """Levée lorsque le fichier d'entrée n'est pas un média valide ou exploitable."""


class CorruptedMediaError(TranscodeError):
    """Levée lorsqu'un flux média est corrompu, tronqué ou indécodable."""


class MediaSplitError(TranscodeError):
    """Levée lorsque le découpage d'une vidéo en segments échoue."""


class CommandTimeoutError(TranscodeError):
    """Levée lorsqu'un sous-processus ffmpeg/ffprobe dépasse le délai imparti."""


class ResourceLimitError(TranscodeError):
    """Levée lorsqu'un média dépasse les limites de ressources configurées."""
