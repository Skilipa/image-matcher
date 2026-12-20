"""Typed errors raised by the image matcher."""


class ImageMatcherError(Exception):
    """Base class for every error this package raises deliberately."""


class ConfigurationError(ImageMatcherError):
    """A configuration value is missing or out of range."""


class ImageLoadError(ImageMatcherError):
    """An image could not be loaded. Subclasses say why."""


class ImageNotFoundError(ImageLoadError):
    """The path does not exist or is not a regular file."""


class ImageTooLargeError(ImageLoadError):
    """The file size or pixel count exceeds the configured limit."""


class UnsupportedImageError(ImageLoadError):
    """The content is not one of the accepted image formats."""


class CorruptImageError(ImageLoadError):
    """The format was recognised but the data is damaged or truncated."""


class CandidateSourceError(ImageMatcherError):
    """The candidate folder or manifest cannot be used."""
