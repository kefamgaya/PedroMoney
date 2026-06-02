from functools import lru_cache

from appwrite.client import Client
from appwrite.services.databases import Databases

from pedro.app.config import Settings, get_settings


def build_client(settings: Settings) -> Client:
    client = Client()
    client.set_endpoint(settings.appwrite_endpoint)
    client.set_project(settings.appwrite_project_id)
    client.set_key(settings.appwrite_api_key)
    return client


def build_databases(client: Client, settings: Settings) -> Databases:
    return Databases(client)


@lru_cache
def get_appwrite_client() -> Client:
    return build_client(get_settings())


@lru_cache
def get_databases() -> Databases:
    return build_databases(get_appwrite_client(), get_settings())
