import uuid
from django.db import models


class Question(models.Model):
    class Type(models.TextChoices):
        MAP_MIXED = "map_mixed", "MAP Mixed Question"
        MAP_PROTRACTOR = "map_protractor", "MAP Protractor"
        MAP_ARRAY_INPUT = "map_array_input", "MAP Array Numeric Input"
        MAP_NUMBER_SYMBOL = "map_number_symbol", "MAP Number & Symbol Placement"
        MAP_IMAGE_CHOICE = "map_image_choice", "MAP Image Choice (A–E)"
        MATHLIVE = "mathlive", "MathLive response"
        MULTIPLE_CHOICE = "multiple_choice", "Multiple choice"
        MULTI_SELECT = "multi_select", "Multi-select"
        YES_NO_MATRIX = "yes_no_matrix", "Yes / No Matrix"
        GRID_LINE_DRAWING = "grid_line_drawing", "Grid Line Drawing"
        EQUATION_BUILDER = "equation_builder", "Equation Builder"
        NUMBER_LINE_DRAG = "number_line_drag", "Number Line Drag"
        DRAG_DROP_IMAGE = "drag_drop_image", "Drag and drop on image"
        PASSAGE_SENTENCE_SELECT = "passage_sentence_select", "Passage Sentence Select"
        PASSAGE_EVENT_ORDER = "passage_event_order", "Reading Event Sequencing"
        PASSAGE_CHOICE = "passage_choice", "Reading Multiple Choice"
        PASSAGE_MULTI = "passage_multi", "Reading Multiple Select"
        PASSAGE_TWO_PART = "passage_two_part", "Passage Two-Part"

    class Subject(models.TextChoices):
        MATH = "math", "Math (M-TEST)"
        MATH_MAP = "math_map", "Math (MAP)"
        ENGLISH = "english", "English (M-TEST)"

    subject = models.CharField("Subject", max_length=20, choices=Subject.choices, default=Subject.MATH)
    prompt = models.TextField("Question prompt")
    question_type = models.CharField("Question type", max_length=30, choices=Type.choices)
    correct_answer = models.CharField("Correct answer", max_length=255, blank=True)
    order = models.PositiveIntegerField("Display order", default=0)
    is_active = models.BooleanField("Active", default=True)
    drag_config = models.JSONField("Drag-and-drop configuration", default=dict, blank=True, help_text="Zones, choices, and correct placements for drag-and-drop image questions.")
    general_annotation = models.TextField("General teacher annotation", blank=True, help_text="Optional note shown only on the teacher explanation page.")

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.get_question_type_display()}: {self.prompt[:50]}"


class Choice(models.Model):
    question = models.ForeignKey(Question, related_name="choices", on_delete=models.CASCADE)
    text = models.CharField("Choice text", max_length=255)
    value = models.CharField("Stored value", max_length=100)
    order = models.PositiveIntegerField("Display order", default=0)
    annotation = models.TextField("Choice annotation", blank=True, help_text="Optional teacher-only explanation for this answer choice.")

    class Meta:
        ordering = ["order", "id"]

    def __str__(self):
        return self.text


class QuestionSet(models.Model):
    title = models.CharField("Question set title", max_length=200)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    questions = models.ManyToManyField(Question, through="QuestionSetItem")
    created_at = models.DateTimeField("Created at", auto_now_add=True)

    def __str__(self):
        return self.title


class QuestionSetItem(models.Model):
    question_set = models.ForeignKey(QuestionSet, related_name="items", on_delete=models.CASCADE)
    question = models.ForeignKey(Question, on_delete=models.PROTECT)
    order = models.PositiveIntegerField("Display order", default=0)

    class Meta:
        ordering = ["order", "id"]
        constraints = [models.UniqueConstraint(fields=["question_set", "question"], name="unique_question_in_set")]


class Submission(models.Model):
    question_set = models.ForeignKey(QuestionSet, related_name="submissions", on_delete=models.CASCADE)
    student_name = models.CharField("Student name", max_length=120)
    submitted_at = models.DateTimeField("Submitted at", auto_now_add=True)

    def __str__(self):
        return f"{self.student_name} - {self.question_set.title}"


class Answer(models.Model):
    submission = models.ForeignKey(Submission, related_name="answers", on_delete=models.CASCADE)
    question = models.ForeignKey(Question, on_delete=models.PROTECT)
    answer_text = models.TextField("Student answer", blank=True)
    is_correct = models.BooleanField("Correct", default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["submission", "question"], name="one_answer_per_question")]


class FreeAnnotation(models.Model):
    question = models.ForeignKey(Question, related_name="free_annotations", on_delete=models.CASCADE)
    text = models.TextField("Annotation")
    x = models.FloatField("Horizontal position")
    y = models.FloatField("Vertical position")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"Note for question {self.question_id}: {self.text[:40]}"
