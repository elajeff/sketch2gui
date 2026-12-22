import unittest

from sketch2gui.layout import tidy
from sketch2gui.models import UIElement


def tidied(*elements):
    bounds = tidy(list(elements))
    return [bounds[element.element_id] for element in elements]


class TidyTests(unittest.TestCase):
    def test_form_gets_one_left_edge_and_even_margins(self):
        panel, *rest = tidied(
            UIElement("panel", 86, 23, 513, 423),
            UIElement("label", 145, 47, 174, 72),
            UIElement("text_field", 145, 129, 370, 56),
            UIElement("text_field", 141, 204, 364, 50),
            UIElement("checkbox", 129, 286, 327, 61),
            UIElement("button", 144, 378, 182, 47),
        )
        self.assertEqual(len({x for x, _, _, _ in rest}), 1)
        email, password = rest[1:3]
        self.assertEqual(email[2:], password[2:])
        left, right = email[0] - panel[0], panel[0] + panel[2] - email[0] - email[2]
        self.assertLessEqual(abs(left - right), 1)

    def test_components_that_belong_apart_stay_apart(self):
        circle, label, indented = tidied(
            UIElement("ellipse", 100, 100, 14, 14), UIElement("label", 118, 98, 80, 20), UIElement("label", 145, 140, 80, 20),
        )
        self.assertGreaterEqual(label[0], circle[0] + circle[2])
        self.assertEqual(indented[0], 145)

    def test_moving_a_panel_moves_its_contents(self):
        _, second, button = tidied(
            UIElement("panel", 50, 20, 300, 200), UIElement("panel", 40, 250, 300, 200), UIElement("button", 60, 300, 80, 30),
        )
        self.assertEqual(second[0], 50)
        self.assertEqual(button[0], 70)


if __name__ == "__main__":
    unittest.main()
