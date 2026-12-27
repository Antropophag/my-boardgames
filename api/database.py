import os

from sqlalchemy import create_engine


def engine_for_process():
    return create_engine(
        os.environ['DATABASE_URL'],
        connect_args={'connect_timeout': 3, 'options': '-c statement_timeout=3000'},
        pool_pre_ping=True,
        pool_size=3,
        max_overflow=0,
        pool_timeout=1,
        hide_parameters=True,
    )
