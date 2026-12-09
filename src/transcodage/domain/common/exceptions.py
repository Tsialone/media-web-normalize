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


class AuthenticationError(TranscodeError):
    """Levée lors d'un échec d'authentification ou de token invalide/expiré."""


class AuthorizationError(TranscodeError):
    """Levée lorsqu'un utilisateur tente d'accéder à une ressource qui ne lui appartient pas."""


class DuplicateUserError(TranscodeError):
    """Levée lorsqu'un email ou nom d'utilisateur existe déjà."""


class JobNotFoundError(TranscodeError):
    """Levée lorsqu'un job demandé est introuvable."""


class JobStateConflictError(TranscodeError):
    """Levée lorsqu'une opération est incompatible avec l'état courant du job."""


class StoredFileNotFoundError(TranscodeError):
    """Levée lorsqu'un fichier enregistré est introuvable."""


class FileStateConflictError(TranscodeError):
    """Levée lorsqu'une opération est incompatible avec l'état ou l'usage du fichier."""


class StatusNotFoundError(TranscodeError):
    """Levée lorsqu'un statut demandé est introuvable."""
