import os

import dj_database_url

DATABASE_POOL_MIN_SIZE = 1
DATABASE_POOL_TIMEOUT_SECONDS = 10


def database_pool_max_size() -> int:
    return int(os.environ.get('DATABASE_POOL_MAX_SIZE', '0'))


def heroku_database() -> dict:
    database = dj_database_url.config(
        env='DATABASE_URL',
        conn_max_age=0,
        conn_health_checks=True,
        ssl_require=True,
    )

    pool_max_size = database_pool_max_size()
    if pool_max_size > 0:
        database.setdefault('OPTIONS', {})['pool'] = {
            'min_size': DATABASE_POOL_MIN_SIZE,
            'max_size': pool_max_size,
            'timeout': DATABASE_POOL_TIMEOUT_SECONDS,
        }

    return database


def testing_database() -> dict:
    return dj_database_url.config(env='TEST_DATABASE_URL')
