import os

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

# on my machine the passwords come from .env; in Docker they come from docker-compose
load_dotenv()


def connect():
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "localhost"),
        port=5432,
        user="noam",
        password=os.environ["POSTGRES_PASSWORD"],
        dbname="jobradar",
        row_factory=dict_row,
    )
