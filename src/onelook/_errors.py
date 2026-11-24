"""The one exception type onelook raises for problems the user can act on."""


class OnelookError(Exception):
    """A problem with the ledger, the files, or the request.

    The command line prints the message and exits with status 2.
    """
