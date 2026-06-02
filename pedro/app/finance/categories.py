from pedro.app.appwrite.repositories import CategoriesRepository


class CategoryNotFoundError(LookupError):
    pass


class CategoriesService:
    def __init__(self, repo: CategoriesRepository) -> None:
        self._repo = repo

    async def resolve(self, slug: str) -> dict:
        cat = await self._repo.get_by_slug(slug)
        if cat is None:
            raise CategoryNotFoundError(f"category not found: {slug}")
        return cat

    async def resolve_or_default(self, slug: str, default_slug: str = "other_expense") -> dict:
        cat = await self._repo.get_by_slug(slug)
        if cat is not None:
            return cat
        fallback = await self._repo.get_by_slug(default_slug)
        if fallback is None:
            raise CategoryNotFoundError(f"category not found: {slug} (no fallback)")
        return fallback
