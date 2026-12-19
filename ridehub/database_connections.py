from functools import wraps

from django.db import connections


def release_database_connections():
    for connection in connections.all(initialized_only=True):
        if not connection.in_atomic_block:
            connection.close_if_unusable_or_obsolete()


def with_released_database_connections(function):
    @wraps(function)
    def wrapper(*args, **kwargs):
        release_database_connections()
        try:
            return function(*args, **kwargs)
        finally:
            release_database_connections()

    return wrapper
