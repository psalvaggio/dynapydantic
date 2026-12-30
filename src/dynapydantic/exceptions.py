"""Custom exception types"""


class Error(Exception):
    """Base class for all dynapydanitc errors"""


class RegistrationError(Error):
    """Occurs when a model cannot be registered"""


class DuplicateDiscriminatorValueError(RegistrationError):
    """Occurs when a discriminator value is already used by another model"""


class AmbiguousDiscriminatorValueError(Error):
    """Occurs when the discriminator value is ambiguous"""


class ConfigurationError(Error):
    """Occurs when the user misconfigured a tracking setup"""


class NoRegisteredTypesError(Error):
    """Occurs when a union is requested from a tracking group with no members"""


class DynapydanticPluginLoadWarning(UserWarning):
    """Occurs when a plugin fails to load and loading continues with a warning"""
