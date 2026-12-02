from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cp
from cp.macros import broadcast_auto_publish as macro
from cp.set_distribution_on_publish import set_distribution_on_publish
from superdesk.tests import AsyncQuartTestCase


class BroadcastAutoPublishMacroTestCase(AsyncQuartTestCase):
    def setUp(self):
        super().setUp()
        self.distributions = {
            cp.PRINT: {
                "name": cp.PRINT,
                "qcode": cp.PRINT,
                "scheme": cp.DISTRIBUTION,
            },
            cp.PRINT_BROADCAST: {
                "name": cp.PRINT_BROADCAST,
                "qcode": cp.PRINT_BROADCAST,
                "scheme": cp.DISTRIBUTION,
            },
            cp.BROADCAST: {
                "name": cp.BROADCAST,
                "qcode": cp.BROADCAST,
                "scheme": cp.DISTRIBUTION,
            },
        }

        async def get_items(_scheme, qcode):
            distribution = self.distributions.get(qcode)
            return [distribution] if distribution else []

        vocabulary_service = SimpleNamespace(
            get_items_async=AsyncMock(side_effect=get_items)
        )
        services = {"vocabularies": vocabulary_service}
        self.vocabularies_patch = patch(
            "cp.set_distribution_on_publish.get_resource_service",
            side_effect=services.__getitem__,
        )
        self.vocabularies_patch.start()
        self.addCleanup(self.vocabularies_patch.stop)

        self.publish_patch = patch(
            "cp.macros.broadcast_auto_publish.internal_destination_auto_publish",
            new_callable=AsyncMock,
        )
        self.publish = self.publish_patch.start()
        self.addCleanup(self.publish_patch.stop)

    @staticmethod
    def make_item(qcode, is_broadcast_updated):
        return {
            "_id": "article-1",
            "subject": [
                {"name": qcode, "qcode": qcode, "scheme": cp.DISTRIBUTION},
                {"name": "Sports", "qcode": "sports", "scheme": "subject"},
            ],
            "extra": {"isBroadcastUpdated": is_broadcast_updated},
        }

    @staticmethod
    def get_distribution(item):
        return next(
            subject
            for subject in item["subject"]
            if subject.get("scheme") == cp.DISTRIBUTION
        )

    async def test_creates_broadcast_copy_without_mutating_original(self):
        item = self.make_item(cp.PRINT_BROADCAST, True)
        original_subjects = [subject.copy() for subject in item["subject"]]

        result = await macro.callback(item, test_kwarg="value")

        self.assertIs(item, result)
        self.assertEqual(original_subjects, item["subject"])
        self.assertEqual(cp.PRINT_BROADCAST, self.get_distribution(item)["qcode"])

        self.publish.assert_awaited_once()
        broadcast_item = self.publish.await_args.args[0]
        self.assertEqual(cp.BROADCAST, self.get_distribution(broadcast_item)["qcode"])
        self.assertEqual(
            next(
                subject for subject in item["subject"] if subject["scheme"] == "subject"
            ),
            next(
                subject
                for subject in broadcast_item["subject"]
                if subject["scheme"] == "subject"
            ),
        )
        self.assertIsNot(item, broadcast_item)
        self.assertIsNot(item["subject"], broadcast_item["subject"])
        self.publish.assert_awaited_once_with(broadcast_item, test_kwarg="value")

    async def test_pre_publish_swap_is_preserved_and_broadcast_copy_is_published(self):
        item = self.make_item(cp.PRINT, True)
        updates = {}
        hook_vocabularies = SimpleNamespace(
            get_items_async=AsyncMock(
                return_value=[self.distributions[cp.PRINT_BROADCAST]]
            )
        )

        with patch(
            "cp.set_distribution_on_publish.get_resource_service",
            return_value=hook_vocabularies,
        ):
            await set_distribution_on_publish(item, updates)

        hook_vocabularies.get_items_async.assert_awaited_once_with(
            cp.DISTRIBUTION, qcode=cp.PRINT_BROADCAST
        )
        result = await macro.callback(item)

        self.assertIs(item, result)
        self.assertEqual(cp.PRINT_BROADCAST, self.get_distribution(item)["qcode"])
        self.assertEqual(item["subject"], updates["subject"])
        self.publish.assert_awaited_once()
        broadcast_item = self.publish.await_args.args[0]
        self.assertEqual(cp.BROADCAST, self.get_distribution(broadcast_item)["qcode"])
        self.assertEqual(
            next(
                subject for subject in item["subject"] if subject["scheme"] == "subject"
            ),
            next(
                subject
                for subject in broadcast_item["subject"]
                if subject["scheme"] == "subject"
            ),
        )

    async def test_creates_broadcast_copy_from_print_without_mutating_original(self):
        item = self.make_item(cp.PRINT, False)
        original_subjects = [subject.copy() for subject in item["subject"]]

        await macro.callback(item)

        self.assertEqual(original_subjects, item["subject"])
        self.assertEqual(cp.PRINT, self.get_distribution(item)["qcode"])
        self.publish.assert_awaited_once()
        self.assertEqual(
            cp.BROADCAST,
            self.get_distribution(self.publish.await_args.args[0])["qcode"],
        )

    async def test_creates_broadcast_copy_when_source_is_already_broadcast(self):
        item = self.make_item(cp.BROADCAST, True)
        original_subjects = [subject.copy() for subject in item["subject"]]

        await macro.callback(item)

        self.assertEqual(original_subjects, item["subject"])
        self.publish.assert_awaited_once()
        self.assertEqual(
            cp.BROADCAST,
            self.get_distribution(self.publish.await_args.args[0])["qcode"],
        )
