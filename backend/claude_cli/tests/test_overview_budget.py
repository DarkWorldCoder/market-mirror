"""The one-page brief adds ad budgets per currency and never across currencies (#303)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import overview  # noqa: E402


class BriefBudgetTotalTests(unittest.TestCase):
    def _heading(self, *budgets):
        # the heading only: every ad's own budget is also printed in the list under it
        ads = [{"creative_id": f"ad{i}", "audience": "Everyone", "platforms": ["instagram"], "budget": b}
               for i, b in enumerate(budgets, 1)]
        html = overview.brief_card({"market_report": {"action_plan": {"ads": ads}}}, {}, None)
        start = html.index("<h4>Budget plan") + len("<h4>")
        return html[start:html.index("</h4>", start)]

    def test_one_currency_is_added_up(self):
        self.assertEqual(self._heading("$500", "$300"), "Budget plan · $800")
        self.assertEqual(self._heading("300 USD", "1,200.50 USD"), "Budget plan · USD 1,500.50")

    def test_two_currencies_are_not_added_up(self):
        self.assertEqual(self._heading("$500", "EUR 300"), "Budget plan · $500 + EUR 300")

    def test_each_currency_has_its_own_total_in_order_of_appearance(self):
        self.assertEqual(self._heading("1,200 EUR", "$500", "300 EUR", "$1,000"), "Budget plan · EUR 1,500 + $1,500")

    def test_a_sign_and_a_code_stay_apart(self):
        # "$" may be Canadian or Australian dollars
        self.assertEqual(self._heading("$500", "USD 300"), "Budget plan · $500 + USD 300")

    def test_words_in_capitals_are_no_currency(self):
        self.assertEqual(self._heading("$500", "MAX $300"), "Budget plan · $800")
        self.assertEqual(self._heading("CPC 2 EUR", "EUR 300"), "Budget plan · EUR 302")
        self.assertEqual(self._heading("$500", "CAD $300"), "Budget plan · $500 + CAD 300")

    def test_an_amount_without_a_currency_joins_no_other(self):
        self.assertEqual(self._heading("$500", "300"), "Budget plan · $500 + 300")
        self.assertEqual(self._heading("500", "300"), "Budget plan · 800")

    def test_the_amount_is_the_number_next_to_the_currency(self):
        for budget, total in {
            "Q3 budget $500": "$500", "Q3 EUR 300": "EUR 300", "2 weeks, EUR 300": "EUR 300", "2 weeks, 300 EUR": "EUR 300",
            "$500, 2 weeks": "$500", "500 USD 2 weeks": "USD 500", "3 ads at $50": "$50", "300 per week in EUR": "EUR 300",
            "USD plan for Q3, €300": "€300",
        }.items():
            with self.subTest(budget):
                self.assertEqual(self._heading(budget), f"Budget plan · {total}")

    def test_a_decimal_comma_is_not_a_thousands_separator(self):
        self.assertEqual(self._heading("€500,50", "€0,5"), "Budget plan · €501")
        self.assertEqual(self._heading("$500,000", "$1,50,000"), "Budget plan · $650,000")

    def test_budgets_without_an_amount_are_left_out(self):
        self.assertEqual(self._heading("to be decided", None, "EUR 300"), "Budget plan · EUR 300")
        self.assertEqual(self._heading("$0", "EUR 300"), "Budget plan · EUR 300")
        self.assertEqual(self._heading("to be decided", None), "Budget plan")
        self.assertEqual(self._heading("$0"), "Budget plan")


if __name__ == "__main__":
    unittest.main()
