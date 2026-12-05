"""Pantry inventory CMS: food pantry staff publish what they have on hand, ideally once a day.

    models.py      Pantry, InventoryItem, InventoryList (pydantic, shared by the API and the stores)
    categories.py  the item categories: the pantry-guide categories of foodpath/data/nutrition/pantry_map.json + "other"
    store.py       pantries, staff assignments and dated lists (MemoryCmsStore | DynamoCmsStore)
    photos.py      photo uploads straight from the browser (presigned S3 POST) and reads for extraction
    extract.py     photo -> suggested items, by Claude on Amazon Bedrock (ClaudeExtractor | FakeExtractor)
    directory.py   staff accounts: find or invite a Cognito user by email
    export.py      the published snapshot FoodPath reads: s3://<bucket>/inventory/current.json
    routes.py      /api/cms/* (FastAPI router, mounted by app/api.py when CMS is configured)
    services.py    builds the above from the environment (CMS=off | memory | aws)

Staff never see each other's pantries: every pantry route checks that the caller is assigned to that pantry (or is an
admin). Extracted items are suggestions only; nothing reaches FoodPath until a person reviews the list and publishes it."""
