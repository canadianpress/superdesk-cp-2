from copy import deepcopy

from quart_babel import lazy_gettext
from superdesk.macros.internal_destination_auto_publish import (
    callback as internal_destination_auto_publish,
)

import cp
from cp.set_distribution_on_publish import (
    get_distribution_subject,
    replace_distribution_subject,
)


async def _build_broadcast_item(item: dict) -> dict:
    """Copy item and set its distribution to BROADCAST."""
    new_distribution = await get_distribution_subject(cp.BROADCAST)
    broadcast_item = deepcopy(item)
    if new_distribution:
        replace_distribution_subject(broadcast_item, new_distribution)

    return broadcast_item


async def callback(item: dict, **kwargs) -> dict:
    """
    Create and publish a broadcast duplicate of item.
    """
    broadcast_item = await _build_broadcast_item(item)
    await internal_destination_auto_publish(broadcast_item, **kwargs)

    return item


name = "broadcast-auto-publish"
label = lazy_gettext("Broadcast Auto Publish")
access_type = "frontend"
action_type = "direct"
