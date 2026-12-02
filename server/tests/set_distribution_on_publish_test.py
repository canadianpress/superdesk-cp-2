from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cp
from cp.set_distribution_on_publish import (
    init_app,
    set_distribution_on_publish,
)
from superdesk.tests.async_case import IsolatedAsyncioTestCase


class SetDistributionOnPublishTestCase(IsolatedAsyncioTestCase):
    @staticmethod
    def get_distribution(item):
        return next(
            subject
            for subject in item["subject"]
            if subject.get("scheme") == cp.DISTRIBUTION
        )

    async def test_swaps_print_to_print_broadcast_before_publish(self):
        target = {
            "name": cp.PRINT_BROADCAST,
            "qcode": cp.PRINT_BROADCAST,
            "scheme": cp.DISTRIBUTION,
        }
        vocabularies = SimpleNamespace(
            get_items_async=AsyncMock(return_value=[target])
        )
        item = {
            "subject": [
                {"name": cp.PRINT, "qcode": cp.PRINT, "scheme": cp.DISTRIBUTION},
                {"name": "Sports", "qcode": "sports", "scheme": "subject"},
            ],
            "extra": {"isBroadcastUpdated": True},
        }
        updates = {}

        with patch(
            "cp.set_distribution_on_publish.get_resource_service",
            return_value=vocabularies,
        ):
            await set_distribution_on_publish(item, updates)

        self.assertEqual(cp.PRINT_BROADCAST, self.get_distribution(item)["qcode"])
        self.assertEqual(item["subject"], updates["subject"])
        self.assertEqual(
            {"name": "Sports", "qcode": "sports", "scheme": "subject"},
            next(
                subject for subject in item["subject"] if subject["scheme"] == "subject"
            ),
        )
        vocabularies.get_items_async.assert_awaited_once_with(
            cp.DISTRIBUTION, qcode=cp.PRINT_BROADCAST
        )

    async def test_swaps_print_broadcast_to_print_when_flag_is_false(self):
        target = {
            "name": cp.PRINT,
            "qcode": cp.PRINT,
            "scheme": cp.DISTRIBUTION,
        }
        vocabularies = SimpleNamespace(
            get_items_async=AsyncMock(return_value=[target])
        )
        item = {
            "subject": [
                {
                    "name": cp.PRINT_BROADCAST,
                    "qcode": cp.PRINT_BROADCAST,
                    "scheme": cp.DISTRIBUTION,
                }
            ],
            "extra": {"isBroadcastUpdated": False},
        }
        updates = {}

        with patch(
            "cp.set_distribution_on_publish.get_resource_service",
            return_value=vocabularies,
        ):
            await set_distribution_on_publish(item, updates)

        self.assertEqual(cp.PRINT, self.get_distribution(item)["qcode"])
        self.assertEqual(item["subject"], updates["subject"])

    async def test_swaps_subject_from_publish_updates_and_updates_item(self):
        target = {
            "name": cp.PRINT_BROADCAST,
            "qcode": cp.PRINT_BROADCAST,
            "scheme": cp.DISTRIBUTION,
        }
        vocabularies = SimpleNamespace(
            get_items_async=AsyncMock(return_value=[target])
        )
        item = {
            "subject": [
                {"name": cp.PRINT, "qcode": cp.PRINT, "scheme": cp.DISTRIBUTION}
            ],
            "extra": {"isBroadcastUpdated": True},
        }
        updates = {
            "subject": [
                {
                    "name": cp.PRINT,
                    "qcode": cp.PRINT,
                    "scheme": cp.DISTRIBUTION,
                },
                {"name": "News", "qcode": "news", "scheme": "subject"},
            ]
        }

        with patch(
            "cp.set_distribution_on_publish.get_resource_service",
            return_value=vocabularies,
        ):
            await set_distribution_on_publish(item, updates)

        self.assertEqual(
            cp.PRINT_BROADCAST,
            self.get_distribution({"subject": updates["subject"]})["qcode"],
        )
        self.assertEqual(item["subject"], updates["subject"])
        self.assertEqual(
            {"name": "News", "qcode": "news", "scheme": "subject"},
            next(
                subject for subject in item["subject"] if subject["scheme"] == "subject"
            ),
        )

    async def test_does_not_change_other_distributions(self):
        item = {
            "subject": [
                {"name": cp.BROADCAST, "qcode": cp.BROADCAST, "scheme": cp.DISTRIBUTION}
            ],
            "extra": {"isBroadcastUpdated": True},
        }
        updates = {}

        with patch("cp.set_distribution_on_publish.get_resource_service") as service:
            await set_distribution_on_publish(item, updates)

        service.assert_not_called()
        self.assertNotIn("subject", updates)

    def test_registers_publish_signal_handler(self):
        with patch("cp.set_distribution_on_publish.item_publish_async") as signal:
            init_app(None)

        signal.connect.assert_called_once_with(set_distribution_on_publish)
