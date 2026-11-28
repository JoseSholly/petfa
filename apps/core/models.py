import uuid

from django.db import models


class BaseModel(models.Model):
    """Abstract base for all domain models.

    The integer ``id`` primary key is used internally (foreign keys, joins,
    service-layer lookups). The ``uuid`` is the only identifier exposed to the
    browser: URLs, form values, query parameters and HTMX requests.
    """

    uuid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
