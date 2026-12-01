from copy import deepcopy

from quart_babel import lazy_gettext
from superdesk import get_resource_service
from superdesk.macros.internal_destination_auto_publish import (
    callback as internal_destination_auto_publish,
)

import cp

DISTRIBUTION_SWAP_MAP = {cp.PRINT: cp.PRINT_BROADCAST, cp.PRINT_BROADCAST: cp.PRINT}


def _should_swap(qcode: str, is_broadcast_updated: bool) -> bool:
    """Return whether an item on ``qcode`` should be swapped.

    The swap source is PRINT_BROADCAST when ``is_broadcast_updated`` is falsy and
    PRINT when it is truthy, so this is true only when the item is on the source
    distribution for the requested direction.
    """
    swap_from = cp.PRINT if is_broadcast_updated else cp.PRINT_BROADCAST
    return qcode == swap_from


async def _get_distribution(qcode: str) -> dict | None:
    """Return the DISTRIBUTION vocabulary item for ``qcode``, or ``None``."""
    distributions = await get_resource_service("vocabularies").get_items_async(
        cp.DISTRIBUTION, qcode=qcode
    )
    return next(iter(distributions), None)


async def _get_swap_distribution(qcode: str, is_broadcast_updated: bool) -> dict | None:
    """
    Return the distribution subject to swap to, or ``None``.

    The target distribution is determined by ``is_broadcast_updated``:

    * ``True``  — the item should end up on PRINT_BROADCAST, so a PRINT item is
      swapped to PRINT_BROADCAST.
    * ``False`` — the item should end up on PRINT, so a PRINT_BROADCAST item is
      swapped to PRINT.

    An item already on the target distribution (or on any distribution other than
    PRINT / PRINT_BROADCAST) is left unchanged, in which case ``None`` is returned.
    """
    if not _should_swap(qcode, is_broadcast_updated):
        return None
    return await _get_distribution(DISTRIBUTION_SWAP_MAP[qcode])


def _swap_distribution(item: dict, distribution: dict) -> None:
    """Replace the item's distribution with ``distribution``."""
    item["subject"] = [
        s for s in item.get("subject", []) if s.get("scheme") != cp.DISTRIBUTION
    ]
    item["subject"].append(distribution)


async def _build_broadcast_item(item: dict) -> dict:
    """Copy `item` and set its distribution to BROADCAST."""
    new_distribution = await _get_distribution(cp.BROADCAST)
    broadcast_item = deepcopy(item)
    if new_distribution:
        _swap_distribution(broadcast_item, new_distribution)

    return broadcast_item


async def callback(item: dict, **kwargs) -> dict:
    """
    Create and publish a broadcast duplicate of `item`.

    - If ``isBroadcastUpdated`` is truthy and the `item` is on PRINT, swap it to PRINT_BROADCAST.
    - If falsy and the `item` is on PRINT_BROADCAST, swap it to PRINT.
    - Copy the item, set its distribution to BROADCAST, and publish the copy.
    """
    distribution = next(
        (s for s in item.get("subject", []) if s.get("scheme") == cp.DISTRIBUTION),
        {},
    )
    is_broadcast_updated = item.get("extra", {}).get("isBroadcastUpdated", False)
    new_distribution = await _get_swap_distribution(
        distribution.get("qcode", ""), is_broadcast_updated
    )
    if new_distribution:
        _swap_distribution(item, new_distribution)

    broadcast_item = await _build_broadcast_item(item)
    await internal_destination_auto_publish(broadcast_item, **kwargs)

    return item


name = "broadcast-auto-publish"
label = lazy_gettext("Broadcast Auto Publish")
access_type = "frontend"
action_type = "direct"
