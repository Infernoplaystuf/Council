"""A stand-in for pypylon.genicam in a shadow run."""
from .pylon import (AccessException, GenericException,  # noqa: F401
                    LogicalErrorException, RuntimeException,
                    TimeoutException, IsWritable, IsReadable, IsAvailable,
                    IsImplemented)
