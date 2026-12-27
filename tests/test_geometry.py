import unittest
from math import cos, pi, sin
from types import SimpleNamespace

from sketch2gui.geometry import MAX_LINE_STROKES, classify_stroke, recognize_sketch
from sketch2gui.models import DesignDocument, Stroke
from tests.helpers import ellipse, line, rectangle


class GeometryTests(unittest.TestCase):
    def test_rectangle_is_recognized(self):
        shape, confidence = classify_stroke(rectangle(20, 20, 250, 80))
        self.assertEqual(shape, "rectangle")
        self.assertGreaterEqual(confidence, 0.65)

    def test_ellipse_is_recognized(self):
        shape, confidence = classify_stroke(ellipse(100, 100, 45, 25))
        self.assertEqual(shape, "ellipse")
        self.assertGreater(confidence, 0.5)

    def test_pill_shaped_button_is_a_rectangle(self):
        arc = [pi * (i / 16 - 0.5) for i in range(17)]
        right = [(200 + 30 * cos(a), 50 + 30 * sin(a)) for a in arc]
        left = [(60 - 30 * cos(a), 50 - 30 * sin(a)) for a in arc]
        bottom = [(200 - 140 * i / 12, 80) for i in range(1, 12)]
        top = [(60 + 140 * i / 12, 20) for i in range(1, 12)]
        shape, _ = classify_stroke(Stroke([*right, *bottom, *left, *top, right[0]]))
        self.assertEqual(shape, "rectangle")

    def test_shaky_box_is_not_an_ellipse(self):
        points = [(x + 7 * sin(y / 9), y + 7 * sin(x / 11)) for x, y in rectangle(50, 50, 150, 100).points]
        self.assertEqual(classify_stroke(Stroke(points))[0], "rectangle")

    def test_small_circle_on_whole_pixels_is_an_ellipse(self):
        circle = ellipse(100, 100, 10, 10)
        shape, _ = classify_stroke(Stroke([(round(x), round(y)) for x, y in circle.points]))
        self.assertEqual(shape, "ellipse")

    def test_straight_line_is_recognized(self):
        shape, confidence = classify_stroke(line(10, 30, 300, 33))
        self.assertEqual(shape, "line")
        self.assertGreater(confidence, 0.7)

    def test_short_straight_stroke_is_not_automatically_a_separator(self):
        self.assertIsNone(classify_stroke(line(20, 20, 28, 21)))

    def test_unclosed_scribble_is_not_forced_to_shape(self):
        scribble = Stroke([(10, 10), (40, 45), (20, 80), (60, 30), (15, 60)])
        self.assertIsNone(classify_stroke(scribble))

    def test_closed_rectangle_becomes_low_confidence_component(self):
        doc = DesignDocument(strokes=[rectangle(30, 30, 220, 75)])
        elements = recognize_sketch(doc)
        self.assertEqual(len(elements), 1)
        self.assertIn(elements[0].element_type, {"panel", "text_field"})
        self.assertTrue(elements[0].needs_review)

    def test_ambiguous_blank_rectangle_is_flagged_for_review(self):
        element = recognize_sketch(DesignDocument(strokes=[rectangle(20, 20, 180, 110)]))[0]
        self.assertTrue(element.needs_review)
        self.assertIn("button", element.alternatives)

    def test_empty_stroke_does_not_break_recognition(self):
        document = DesignDocument(strokes=[Stroke([]), rectangle(20, 20, 180, 110)])
        elements = recognize_sketch(document)
        self.assertEqual(len(elements), 1)

    def test_closed_rectangle_with_horizontal_and_vertical_divider_suggests_table(self):
        outer = rectangle(20, 20, 320, 180)
        dividers = [line(35, 100, 305, 100), line(170, 35, 170, 165)]
        elements = recognize_sketch(DesignDocument(strokes=[outer, *dividers]))
        outer_element = max(elements, key=lambda e: e.width * e.height)
        self.assertEqual(outer_element.element_type, "table")
        self.assertEqual((outer_element.table_rows, outer_element.table_columns), (2, 2))

    def test_tall_letters_in_a_box_do_not_make_a_table(self):
        letters = [line(80, 46, 80, 74), line(92, 46, 92, 74), line(104, 55, 104, 74)]
        elements = recognize_sketch(DesignDocument(strokes=[rectangle(40, 38, 160, 82), *letters]))
        self.assertEqual([element.element_type for element in elements], ["button"])

    def test_multistroke_table_is_recognized_as_one_table(self):
        strokes = [
            line(50, 50, 250, 50), line(50, 150, 250, 150),
            line(50, 50, 50, 150), line(250, 50, 250, 150),
            line(150, 50, 150, 150), line(50, 100, 250, 100),
        ]
        elements = recognize_sketch(DesignDocument(strokes=strokes))
        tables = [element for element in elements if element.element_type == "table"]
        self.assertEqual(len(tables), 1)
        self.assertEqual((tables[0].table_rows, tables[0].table_columns), (2, 2))
        self.assertEqual(len(tables[0].source_stroke_ids), 6)
        self.assertFalse(any(element.element_type == "line" for element in elements))

    def test_four_separate_edges_are_recognized_as_a_box(self):
        strokes = [
            line(40, 40, 240, 40), line(40, 130, 240, 130),
            line(40, 40, 40, 130), line(240, 40, 240, 130),
        ]
        elements = recognize_sketch(DesignDocument(strokes=strokes))
        self.assertEqual(len(elements), 1)
        self.assertEqual(elements[0].element_type, "panel")
        self.assertTrue(elements[0].needs_review)
        self.assertIn("button", elements[0].alternatives)
        self.assertFalse(any(element.element_type == "table" for element in elements))

    def test_word_in_a_four_line_box_makes_a_button(self):
        outline = [line(40, 38, 160, 38), line(40, 82, 160, 82), line(40, 38, 40, 82), line(160, 38, 160, 82)]
        word = [Stroke([(x, 50), (x + 16, 50), (x, 70), (x + 16, 70)]) for x in (75, 98)]
        elements = recognize_sketch(
            DesignDocument(strokes=[*outline, *word]), ocr=lambda image: SimpleNamespace(text="ZZ", confidence=0.95),
        )
        self.assertEqual([(e.element_type, e.text) for e in elements], [("button", "ZZ")])

    def test_unrecognized_doodle_does_not_create_a_fake_panel(self):
        doodle = Stroke([(10, 20), (18, 13), (27, 20), (19, 28), (10, 20), (18, 13), (24, 17)])
        elements = recognize_sketch(DesignDocument(strokes=[doodle]))
        self.assertFalse(any(element.element_type == "panel" for element in elements))

    def test_two_horizontal_rules_suggest_table(self):
        outer = rectangle(20, 20, 320, 180)
        rules = [line(35, 70, 305, 70), line(35, 115, 305, 115)]
        elements = recognize_sketch(DesignDocument(strokes=[outer, *rules]))
        outer_element = max(elements, key=lambda e: e.width * e.height)
        self.assertEqual(outer_element.element_type, "table")
        self.assertIn("panel", outer_element.alternatives)

    def test_panel_keeps_its_title_and_circle(self):
        title = [line(60, 50, 60, 70), line(60, 60, 72, 60), line(72, 50, 72, 70)]
        button = rectangle(80, 200, 200, 240)
        for contents in ([*title, button, ellipse(300, 220, 15, 15)], [*title, ellipse(300, 220, 15, 15)]):
            with self.subTest(contents=len(contents)):
                elements = recognize_sketch(
                    DesignDocument(strokes=[rectangle(40, 40, 400, 280), *contents]),
                    ocr=lambda image: SimpleNamespace(text="Hi", confidence=0.95),
                )
                kinds = {element.element_type for element in elements}
                self.assertEqual(kinds, {"panel", "label", "ellipse"})

    def test_square_with_a_label_becomes_a_checkbox(self):
        word = [Stroke([(x, 50), (x + 12, 50), (x, 70), (x + 12, 70)]) for x in (100, 116)]
        tick = Stroke([(73, 60), (79, 68), (96, 44)])
        ocr = lambda image: SimpleNamespace(text="Remember", confidence=0.95)
        for strokes in ([rectangle(68, 50, 90, 72), *word], [rectangle(68, 50, 90, 72), tick, *word]):
            with self.subTest(strokes=len(strokes)):
                elements = recognize_sketch(DesignDocument(strokes=strokes), ocr=ocr)
                self.assertEqual([(e.element_type, e.text) for e in elements], [("checkbox", "Remember")])
                self.assertEqual(elements[0].checked, tick in strokes)
                self.assertEqual(len(elements[0].source_stroke_ids), len(strokes))

    def test_choices_drawn_close_together_stay_apart(self):
        def choice(x, mark):
            return [mark, *(line(x + offset, 100, x + offset, 124) for offset in (40, 50, 60))]

        read = lambda image: SimpleNamespace(text="Yes", confidence=0.9)
        for expected, marks in (
            (["checkbox", "checkbox"], [rectangle(60, 101, 82, 123), rectangle(140, 101, 162, 123)]),
            (["ellipse", "ellipse", "label", "label"], [ellipse(71, 112, 11, 11), ellipse(151, 112, 11, 11)]),
        ):
            with self.subTest(expected=expected):
                strokes = choice(60, marks[0]) + choice(140, marks[1])
                elements = recognize_sketch(DesignDocument(strokes=strokes), ocr=read)
                self.assertEqual(sorted(e.element_type for e in elements), expected)

    def test_picture_box_beside_a_name_stays_a_panel(self):
        name = [Stroke([(x, 70), (x + 12, 70), (x, 90), (x + 12, 90)]) for x in (165, 181)]
        elements = recognize_sketch(
            DesignDocument(strokes=[rectangle(70, 40, 150, 120), *name]),
            ocr=lambda image: SimpleNamespace(text="Maria", confidence=0.95),
        )
        self.assertEqual(sorted(element.element_type for element in elements), ["label", "panel"])

    def test_writing_over_the_outline_belongs_to_the_box(self):
        word = [line(58, 60, 58, 90), line(52, 75, 90, 75), line(100, 60, 100, 108)]
        elements = recognize_sketch(
            DesignDocument(strokes=[rectangle(55, 50, 180, 100), *word]),
            ocr=lambda image: SimpleNamespace(text="Hi", confidence=0.95),
        )
        self.assertEqual([(e.element_type, e.text) for e in elements], [("button", "Hi")])
        self.assertEqual(len(elements[0].source_stroke_ids), 4)

    def test_checkbox_size_follows_its_label(self):
        word = [Stroke([(x, 50), (x + 35, 50), (x, 110), (x + 35, 110)]) for x in (160, 210)]
        elements = recognize_sketch(
            DesignDocument(strokes=[rectangle(68, 55, 130, 100), *word]),
            ocr=lambda image: SimpleNamespace(text="Remember", confidence=0.95),
        )
        self.assertEqual([(e.element_type, e.checked) for e in elements], [("checkbox", False)])

    def test_ocr_keyword_suggests_search_field(self):
        outer = rectangle(20, 20, 320, 80)
        label_strokes = [Stroke([(45, 41), (49, 46), (53, 42), (57, 47), (62, 41)])]
        fake_ocr = lambda image: SimpleNamespace(text="Search", confidence=0.82)
        elements = recognize_sketch(DesignDocument(strokes=[outer, *label_strokes]), ocr=fake_ocr)
        self.assertEqual(elements[0].element_type, "search_field")
        self.assertEqual((elements[0].text, elements[0].placeholder), ("", "Search"))
        self.assertAlmostEqual(elements[0].ocr_confidence, 0.82)
        self.assertFalse(elements[0].needs_review)

    def test_invalid_ocr_confidence_does_not_discard_recognized_text(self):
        outer = rectangle(20, 20, 320, 80)
        label_strokes = [Stroke([(45, 41), (49, 46), (53, 42), (57, 47), (62, 41)])]
        result = SimpleNamespace(text="Search", confidence="not-a-score")

        elements = recognize_sketch(
            DesignDocument(strokes=[outer, *label_strokes]), ocr=lambda image: result
        )

        self.assertEqual(elements[0].placeholder, "Search")
        self.assertIsNone(elements[0].ocr_confidence)
        self.assertTrue(elements[0].needs_review)

    def test_low_ocr_score_flags_container_suggestion_for_review(self):
        outer = rectangle(20, 20, 320, 80)
        label_strokes = [Stroke([(45, 41), (49, 46), (53, 42), (57, 47), (62, 41)])]
        fake_ocr = lambda image: SimpleNamespace(text="Search", confidence=0.20)

        elements = recognize_sketch(DesignDocument(strokes=[outer, *label_strokes]), ocr=fake_ocr)

        self.assertEqual(elements[0].element_type, "search_field")
        self.assertEqual(elements[0].placeholder, "Search")
        self.assertTrue(elements[0].needs_review)
        self.assertAlmostEqual(elements[0].ocr_confidence, 0.20)

    def test_a_keyword_inside_a_longer_word_does_not_make_a_field(self):
        outer = rectangle(20, 20, 180, 80)
        word = Stroke([(45, 41), (49, 46), (53, 42), (57, 47), (62, 41)])
        for text in ("Findings", "Research", "Emails"):
            with self.subTest(text=text):
                elements = recognize_sketch(
                    DesignDocument(strokes=[outer, word]),
                    ocr=lambda image: SimpleNamespace(text=text, confidence=0.9),
                )
                self.assertEqual(elements[0].element_type, "button")

    def test_word_at_the_left_of_a_wide_box_is_a_field_hint(self):
        box = rectangle(20, 20, 320, 60)
        for x, expected in ((30, ("text_field", "", "Name", True)), (90, ("button", "Name", "", False))):
            with self.subTest(x=x):
                word = [line(x, 30, x, 50), line(x + 60, 30, x + 60, 50)]
                element = recognize_sketch(
                    DesignDocument(strokes=[box, *word]), ocr=lambda image: SimpleNamespace(text="Name", confidence=0.9),
                )[0]
                self.assertEqual((element.element_type, element.text, element.placeholder, element.needs_review), expected)

    def test_nested_rectangles_infer_panel_and_keep_child(self):
        outer = rectangle(10, 10, 400, 280)
        inner = rectangle(50, 50, 250, 100)
        elements = recognize_sketch(DesignDocument(strokes=[outer, inner]))
        self.assertEqual(len(elements), 2)
        outer_element = max(elements, key=lambda e: e.width*e.height)
        self.assertEqual(outer_element.element_type, "panel")
        self.assertTrue(any(e.element_id != outer_element.element_id for e in elements))

    def test_closed_letter_in_a_box_is_part_of_the_word(self):
        letter_d = [(70, 46), (80, 48), (86, 54), (87, 60), (86, 66), (80, 72), (70, 74), (70, 60), (70, 46)]
        letters = [Stroke(letter_d), Stroke([(94, 46), (112, 46), (94, 74), (112, 74)])]
        elements = recognize_sketch(DesignDocument(strokes=[rectangle(40, 30, 160, 90), *letters]))
        self.assertEqual([element.element_type for element in elements], ["button"])

    def test_circle_before_a_label_stays_a_circle(self):
        word = [line(95, 50, 95, 70), line(95, 60, 107, 60), line(107, 50, 107, 70)]
        elements = recognize_sketch(
            DesignDocument(strokes=[ellipse(72, 60, 10, 10), *word]),
            ocr=lambda image: SimpleNamespace(text="H", confidence=0.95),
        )
        self.assertEqual(sorted(element.element_type for element in elements), ["ellipse", "label"])

    def test_round_letter_fits_the_spacing_of_its_word(self):
        # The gap after the circle is the same in both, only the letters after it differ.
        for letter_gap, expected in ((14, ["label"]), (4, ["ellipse", "label"])):
            letters = [Stroke([(x, 50), (x + 12, 50), (x, 70), (x + 12, 70)])
                       for x in (96, 108 + letter_gap, 120 + 2 * letter_gap)]
            with self.subTest(letter_gap=letter_gap):
                elements = recognize_sketch(
                    DesignDocument(strokes=[ellipse(72, 60, 10, 10), *letters]),
                    ocr=lambda image: SimpleNamespace(text="Ozzz", confidence=0.95),
                )
                self.assertEqual(sorted(element.element_type for element in elements), expected)

    def test_square_touching_its_label_is_not_a_letter(self):
        letters = [Stroke([(x, 50), (x + 12, 50), (x, 70), (x + 12, 70)]) for x in (92, 108)]
        elements = recognize_sketch(DesignDocument(strokes=[rectangle(68, 50, 90, 72), *letters]))
        self.assertEqual([element.element_type for element in elements], ["panel"])

    def test_circle_with_a_gap_or_overlap_is_still_a_circle(self):
        for turn in (0.92, 1.08):
            with self.subTest(turn=turn):
                points = [(200 + 80 * cos(2 * pi * turn * i / 40), 200 + 70 * sin(2 * pi * turn * i / 40)) for i in range(41)]
                elements = recognize_sketch(DesignDocument(strokes=[Stroke(points)]))
                self.assertEqual([e.element_type for e in elements], ["ellipse"])

    def test_ocr_can_create_label_from_strokes_outside_controls(self):
        strokes = [
            Stroke([(30, 40), (34, 30), (38, 40)]),
            Stroke([(42, 40), (42, 30), (47, 40)]),
            Stroke([(52, 30), (52, 40)]),
        ]
        fake_ocr = lambda image: SimpleNamespace(text="OK", confidence=0.91)
        elements = recognize_sketch(DesignDocument(strokes=strokes), ocr=fake_ocr)
        labels = [element for element in elements if element.element_type == "label"]
        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].text, "OK")
        self.assertEqual(len(labels[0].source_stroke_ids), 3)
        self.assertFalse(labels[0].needs_review)
        self.assertFalse(any(element.element_type == "line" for element in elements))

    def test_ocr_separates_two_handwritten_lines(self):
        strokes = [
            Stroke([(30, 40), (34, 30), (38, 40)]),
            Stroke([(42, 40), (42, 30), (47, 40)]),
            Stroke([(52, 30), (52, 40)]),
            Stroke([(30, 130), (34, 120), (38, 130)]),
            Stroke([(42, 130), (42, 120), (47, 130)]),
            Stroke([(52, 120), (52, 130)]),
        ]
        results = iter([
            SimpleNamespace(text="Hello", confidence=0.98),
            SimpleNamespace(text="HELLO", confidence=0.98),
        ])

        elements = recognize_sketch(DesignDocument(strokes=strokes), ocr=lambda image: next(results))
        labels = [element for element in elements if element.element_type == "label"]

        self.assertEqual([label.text for label in labels], ["Hello", "HELLO"])
        self.assertEqual(len(labels), 2)
        self.assertFalse(any(element.element_type == "line" for element in elements))

    def test_box_is_found_however_many_strokes_it_takes(self):
        drawings = {
            "left side, then the rest": [line(143, 379, 145, 432), Stroke([(146, 380), (328, 375), (326, 430), (138, 429)])],
            "two corners": [Stroke([(140, 430), (140, 380), (330, 382)]), Stroke([(334, 378), (328, 430), (146, 432)])],
            "one side in two pieces": [line(140, 380, 230, 382), line(236, 380, 330, 380), line(140, 384, 142, 430),
                                       Stroke([(330, 384), (330, 430), (144, 432)])],
        }
        for name, strokes in drawings.items():
            with self.subTest(name):
                elements = recognize_sketch(DesignDocument(strokes=strokes))
                self.assertEqual([len(e.source_stroke_ids) for e in elements], [len(strokes)])
                self.assertNotEqual(elements[0].element_type, "line")

    def test_field_and_table_line_inside_a_box_drawn_in_two_strokes(self):
        outline = [line(60, 40, 62, 300), Stroke([(60, 42), (460, 40), (458, 300), (64, 302)])]
        field = [line(100, 80, 100, 130), Stroke([(102, 80), (400, 82), (400, 130), (100, 130)])]
        elements = recognize_sketch(DesignDocument(strokes=[*outline, *field]))
        self.assertEqual(sorted(e.element_type for e in elements), ["panel", "text_field"])

        lines = [line(56, 130, 464, 128), line(62, 215, 450, 216), line(260, 36, 262, 306)]
        elements = recognize_sketch(DesignDocument(strokes=[*outline, *lines]))
        self.assertEqual([(e.element_type, e.table_rows, e.table_columns) for e in elements], [("table", 3, 2)])

    def test_small_checkbox_drawn_as_four_loose_lines(self):
        loose_corners = [line(72, 61, 90, 60), line(66, 80, 92, 79), line(70, 62, 70, 84), line(90, 55, 90, 83)]
        letter_near = [line(71, 60, 97, 59), line(75, 85, 97, 84), line(70, 62, 71, 84), line(93, 61, 95, 86)]
        word = [line(103, 60, 103, 86), *(Stroke([(x, 72), (x + 12, 66), (x + 8, 84)]) for x in (110, 128, 146))]
        for square in (loose_corners, letter_near):
            elements = recognize_sketch(
                DesignDocument(strokes=[*square, *word]), ocr=lambda image: SimpleNamespace(text="Read", confidence=0.95),
            )
            self.assertEqual([(e.element_type, e.checked) for e in elements], [("checkbox", False)])

    def test_lines_of_a_large_table_are_not_more_boxes(self):
        outline = [line(60, 40, 60, 360), Stroke([(60, 40), (540, 40), (540, 360), (60, 360)])]
        rows = [line(62, y, 538, y) for y in range(80, 360, 40)]
        columns = [line(x, 42, x, 358) for x in range(120, 540, 60)]
        elements = recognize_sketch(DesignDocument(strokes=[*outline, *rows, *columns]))
        self.assertEqual([(e.element_type, e.table_rows, e.table_columns) for e in elements], [("table", 8, 8)])

    def test_writing_in_a_table_goes_into_its_cell(self):
        table = [rectangle(20, 20, 320, 140), line(20, 80, 320, 80), line(170, 20, 170, 140)]
        writing = [line(40, 40, 40, 60), line(52, 40, 52, 60), line(200, 100, 200, 120), ellipse(80, 110, 8, 11)]
        texts = iter(("Hi", "1", "0"))
        document = DesignDocument(strokes=table + writing)
        elements = recognize_sketch(document, ocr=lambda image: SimpleNamespace(text=next(texts), confidence=0.9))
        self.assertEqual([(e.element_type, e.table_cells) for e in elements], [("table", [["Hi", ""], ["0", "1"]])])
        self.assertFalse(elements[0].needs_review)
        # Without OCR the words are missing, so the table has to be checked.
        self.assertTrue(recognize_sketch(document)[0].needs_review)

    def test_capital_letters_side_by_side_are_not_a_box(self):
        letter_e = [line(60, 50, 60, 90), line(60, 50, 84, 50), line(60, 70, 80, 70), line(60, 90, 84, 90)]
        letter_f = [line(88, 50, 88, 90), line(88, 50, 112, 50), line(88, 70, 106, 70)]
        elements = recognize_sketch(
            DesignDocument(strokes=[*letter_e, *letter_f]), ocr=lambda image: SimpleNamespace(text="EF", confidence=0.95),
        )
        self.assertEqual([e.element_type for e in elements], ["label"])

    def test_round_letter_joins_word_but_distant_circle_remains(self):
        strokes = [
            Stroke([(30, 30), (35, 110)]),
            Stroke([(60, 40), (60, 108)]),
        ]
        round_letter = ellipse(103, 100, 13, 13)
        separate_circle = ellipse(260, 100, 15, 15)

        elements = recognize_sketch(
            DesignDocument(strokes=[*strokes, round_letter, separate_circle]),
            ocr=lambda image: SimpleNamespace(text="Hello", confidence=0.95),
        )

        labels = [item for item in elements if item.element_type == "label"]
        self.assertEqual(len(labels), 1)
        self.assertIn(round_letter.stroke_id, labels[0].source_stroke_ids)

        ellipses = [item for item in elements if item.element_type == "ellipse"]
        self.assertEqual(len(ellipses), 1)
        self.assertEqual(ellipses[0].source_stroke_ids, [separate_circle.stroke_id])

    def test_word_with_a_dot_and_uneven_letters_is_one_label(self):
        # Sorted by height, the first and last letters come before the ones between them.
        word = [line(60, 50, 60, 90), line(80, 68, 80, 90), line(100, 66, 100, 90), line(120, 67, 120, 90),
                line(140, 50, 140, 90), Stroke([(80, 52), (82, 53)])]
        elements = recognize_sketch(
            DesignDocument(strokes=word), ocr=lambda image: SimpleNamespace(text="hint", confidence=0.95),
        )
        self.assertEqual([len(element.source_stroke_ids) for element in elements], [len(word)])

    def test_arms_drawn_past_the_stem_stay_in_the_word(self):
        letter_e = [line(60, 50, 76, 50), line(60, 90, 76, 90), line(62, 50, 62, 90), line(64, 70, 74, 70)]
        word = [*letter_e, Stroke([(84, 60), (100, 60), (84, 90), (100, 90)])]
        elements = recognize_sketch(
            DesignDocument(strokes=word), ocr=lambda image: SimpleNamespace(text="EZ", confidence=0.95),
        )
        self.assertEqual([len(element.source_stroke_ids) for element in elements], [len(word)])

    def test_tall_writing_is_drawn_thicker_for_ocr(self):
        images = []

        def ocr(image):
            images.append(image)
            return SimpleNamespace(text="l", confidence=0.95)

        recognize_sketch(DesignDocument(strokes=[line(60, 50, 60, 140), line(80, 50, 80, 140)]), ocr=ocr)
        image = images[0].convert("L")
        row = [image.getpixel((x, image.height // 2)) < 128 for x in range(image.width)]
        self.assertGreaterEqual(sum(row), 2 * 0.03 * image.height)

    def test_mouse_steps_are_smoothed_for_ocr(self):
        steps = [point for i in range(20) for point in ((60 + 4 * i, 50 + 4 * i), (64 + 4 * i, 50 + 4 * i))]
        images = []

        def ocr(image):
            images.append(image.convert("L"))
            return SimpleNamespace(text="x", confidence=0.95)

        recognize_sketch(DesignDocument(strokes=[Stroke(steps), line(150, 50, 150, 126)]), ocr=ocr)
        image = images[0]
        # Where the ink starts in each row. A straight diagonal moves about a pixel per row, a step 12.
        starts = [next(x for x in range(image.width) if image.getpixel((x, y)) < 128) for y in range(60, 220)]
        self.assertLess(max(b - a for a, b in zip(starts, starts[1:])), 5)

    def test_level_strokes_reach_ocr(self):
        images = []

        def ocr(image):
            images.append(image.convert("L"))
            return SimpleNamespace(text="--", confidence=0.95)

        for slant in (0, 1e-7):
            with self.subTest(slant=slant):
                images.clear()
                recognize_sketch(DesignDocument(strokes=[line(60, 50, 78, 50 + slant), line(88, 50, 106, 50)]), ocr=ocr)
                self.assertLess(images[0].getextrema()[0], 128)

    def test_empty_ocr_text_does_not_create_a_label(self):
        strokes = [
            Stroke([(30, 40), (34, 30), (38, 40)]),
            Stroke([(42, 40), (42, 30), (47, 40)]),
            Stroke([(52, 30), (52, 40)]),
        ]
        result = SimpleNamespace(text="  ", confidence=None)

        document = DesignDocument(strokes=strokes)
        elements = recognize_sketch(document, ocr=lambda image: result)

        self.assertFalse(any(element.element_type == "label" for element in elements))
        self.assertEqual(document.strokes, strokes)

    def test_ocr_punctuation_is_preserved_as_a_text_suggestion(self):
        strokes = [
            Stroke([(30, 40), (34, 30), (38, 40)]),
            Stroke([(42, 40), (42, 30), (47, 40)]),
            Stroke([(52, 30), (52, 40)]),
        ]
        result = SimpleNamespace(text="?!.", confidence=0.42)

        elements = recognize_sketch(DesignDocument(strokes=strokes), ocr=lambda image: result)
        labels = [element for element in elements if element.element_type == "label"]

        self.assertEqual(len(labels), 1)
        self.assertEqual(labels[0].text, "?!.")
        self.assertTrue(labels[0].needs_review)

    def test_low_ocr_score_flags_standalone_label_for_review(self):
        strokes = [
            Stroke([(30, 40), (34, 30), (38, 40)]),
            Stroke([(42, 40), (42, 30), (47, 40)]),
            Stroke([(52, 30), (52, 40)]),
        ]
        fake_ocr = lambda image: SimpleNamespace(text="OK", confidence=0.20)

        elements = recognize_sketch(DesignDocument(strokes=strokes), ocr=fake_ocr)
        label = next(element for element in elements if element.element_type == "label")

        self.assertEqual(label.text, "OK")
        self.assertTrue(label.needs_review)
        self.assertAlmostEqual(label.ocr_confidence, 0.20)

    def test_diagonal_line_remains_freehand_ink(self):
        stroke = line(40, 40, 120, 140)
        self.assertEqual(recognize_sketch(DesignDocument(strokes=[stroke])), [])

    def test_too_many_lines_report_skipped_grouping(self):
        strokes = [line(10, y, 70, y) for y in range(MAX_LINE_STROKES + 1)]
        skipped = []
        found = recognize_sketch(
            DesignDocument(strokes=strokes), on_grouping_skipped=lambda: skipped.append(True),
        )
        self.assertEqual(skipped, [True])
        self.assertTrue(all(element.element_type == "line" for element in found))

    def test_recognized_line_at_the_edge_stays_on_the_canvas(self):
        document = DesignDocument(strokes=[line(798, 100, 798, 300)])
        element = recognize_sketch(document)[0]
        self.assertEqual(element.x + element.width, document.width)

    def test_empty_document_returns_no_elements(self):
        self.assertEqual(recognize_sketch(DesignDocument()), [])

    def test_unrecognized_strokes_are_not_lost_from_source_document(self):
        stroke = Stroke([(10, 10), (15, 25), (12, 33), (40, 50)])
        document = DesignDocument(strokes=[stroke])
        recognize_sketch(document)
        self.assertEqual(document.strokes, [stroke])
