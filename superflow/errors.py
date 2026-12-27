"""The one kind of error that is shown to the user."""


class UserError(RuntimeError):
    """Something went wrong, and the message says it in a plain sentence, with what the user can do.

    Every part of SuperFlow has its own kind of this error. Any other error is a
    mistake in SuperFlow. It goes to the log with all details.
    """
