from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import cp
from cp.macros import broadcast_auto_publish as macro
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
        self.vocabularies_patch = patch(
            "cp.macros.broadcast_auto_publish.get_resource_service",
            return_value=vocabulary_service,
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

    async def test_flag_true_swaps_print_to_print_broadcast_and_publishes_broadcast_copy(
        self,
    ):
        item = self.make_item(cp.PRINT, True)

        result = await macro.callback(item, test_kwarg="value")

        self.assertIs(item, result)
        self.assertEqual(cp.PRINT_BROADCAST, self.get_distribution(item)["qcode"])
        self.assertEqual(
            {"name": "Sports", "qcode": "sports", "scheme": "subject"},
            next(
                subject for subject in item["subject"] if subject["scheme"] == "subject"
            ),
        )

        published_item = self.publish.await_args.args[0]
        self.assertEqual(cp.BROADCAST, self.get_distribution(published_item)["qcode"])
        self.assertEqual(
            next(
                subject for subject in item["subject"] if subject["scheme"] == "subject"
            ),
            next(
                subject
                for subject in published_item["subject"]
                if subject["scheme"] == "subject"
            ),
        )
        self.assertIsNot(item, published_item)
        self.assertIsNot(item["subject"], published_item["subject"])
        self.publish.assert_awaited_once_with(published_item, test_kwarg="value")

    async def test_flag_false_swaps_print_broadcast_to_print_and_publishes_broadcast_copy(
        self,
    ):
        item = self.make_item(cp.PRINT_BROADCAST, False)

        await macro.callback(item)

        self.assertEqual(cp.PRINT, self.get_distribution(item)["qcode"])
        published_item = self.publish.await_args.args[0]
        self.assertEqual(cp.BROADCAST, self.get_distribution(published_item)["qcode"])

    async def test_other_distribution_is_not_swapped_on_original(self):
        item = self.make_item(cp.BROADCAST, True)
        original_subjects = [subject.copy() for subject in item["subject"]]

        await macro.callback(item)

        self.assertEqual(original_subjects, item["subject"])
        published_item = self.publish.await_args.args[0]
        self.assertEqual(cp.BROADCAST, self.get_distribution(published_item)["qcode"])
