import unittest

from catalog import matching_ids, ordered_unique, repeated_total


class BehaviorTests(unittest.TestCase):
    def test_order_and_unhashable_values(self):
        self.assertEqual(ordered_unique([5, 2, 5, 1]), [5, 2, 1])
        self.assertEqual(ordered_unique([[1], [2], [1]]), [[1], [2]])
        self.assertEqual(ordered_unique([]), [])

    def test_matching_record_order_and_duplicates(self):
        records = [{'id': 2}, {'id': 1}, {'id': 2}]
        self.assertEqual(matching_ids(records, [2, 2]), [2, 2])
        self.assertEqual(matching_ids(records, []), [])

    def test_totals(self):
        self.assertEqual(repeated_total([1, -2, 4], 3), 9)
        self.assertEqual(repeated_total([1], -1), 0)


if __name__ == '__main__':
    unittest.main()
