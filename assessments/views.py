import json
import re
from decimal import Decimal, InvalidOperation
from django.contrib import messages
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.clickjacking import xframe_options_sameorigin
from .forms import ChoiceFormSet, QuestionSetCreateForm, TeacherQuestionForm
from .models import Answer, FreeAnnotation, Question, QuestionSet, Submission


def home(request):
    question_sets = (
        QuestionSet.objects
        .annotate(
            question_count=Count("items", distinct=True),
            submission_count=Count("submissions", distinct=True),
        )
        .order_by("-created_at")
    )
    question_sets = list(question_sets.prefetch_related("items__question"))
    for question_set in question_sets:
        subjects = {item.question.subject for item in question_set.items.all()}
        question_set.subject_label = (dict(Question.Subject.choices).get(next(iter(subjects)), "Unknown") if len(subjects) == 1 else "Mixed" if subjects else "No subject")
    return render(request, "assessments/teacher_home.html", {
        "question_sets": question_sets,
    })


def teacher_create_set(request):
    if request.method == "POST":
        form = QuestionSetCreateForm(request.POST)
        if form.is_valid():
            selected_subjects = {q.subject for q in form.cleaned_data["questions"]}
            if len(selected_subjects) != 1:
                form.add_error("questions", "An assessment must contain questions from one subject only.")
        if form.is_valid():
            question_set = form.save()
            return redirect("home")
    else:
        form = QuestionSetCreateForm()
    available = list(form.fields["questions"].queryset)
    math_questions = [q for q in available if q.subject == Question.Subject.MATH]
    map_questions = [q for q in available if q.subject == Question.Subject.MATH_MAP]
    english_questions = [q for q in available if q.subject == Question.Subject.ENGLISH]
    # English reading items that share the same passage are presented as one
    # passage-level item in Create Assessment, with their subquestions inside.
    english_groups = []
    by_passage = {}
    for q in english_questions:
        passage = (q.drag_config or {}).get("passage", "")
        key = passage.strip() or f"question-{q.pk}"
        if key not in by_passage:
            by_passage[key] = {"title": "A Few New Neighbors" if "A Few New Neighbors" in passage else q.prompt.splitlines()[0][:90], "passage": passage, "questions": []}
            english_groups.append(by_passage[key])
        by_passage[key]["questions"].append(q)
    return render(request, "assessments/teacher_create_set.html", {"form": form, "math_questions": math_questions, "map_questions": map_questions, "english_groups": english_groups})


def teacher_edit_set(request, public_id):
    question_set = get_object_or_404(QuestionSet, public_id=public_id)
    existing_items = list(question_set.items.select_related("question").order_by("order", "id"))
    existing_ids = [item.question_id for item in existing_items]
    subjects = {item.question.subject for item in existing_items}
    subject_choices = dict(Question.Subject.choices)
    # Existing mixed-subject assessments must be reviewed before changing their questions.
    fixed_subject = next(iter(subjects)) if len(subjects) == 1 else None
    mixed_subjects = len(subjects) > 1
    if request.method == "POST":
        form = QuestionSetCreateForm(request.POST)
    else:
        form = QuestionSetCreateForm(initial={"title": question_set.title, "questions": existing_ids})
    # Include inactive previously assigned questions, but never expose another subject.
    available = form.fields["questions"].queryset | Question.objects.filter(pk__in=existing_ids)
    if fixed_subject:
        available = available.filter(subject=fixed_subject)
    form.fields["questions"].queryset = available.distinct()
    if request.method == "POST":
        if mixed_subjects:
            form.add_error(None, "This assessment already contains multiple subjects. Please resolve its existing questions before editing.")
        elif form.is_valid():
            selected = list(form.cleaned_data["questions"])
            selected_subjects = {q.subject for q in selected}
            if len(selected_subjects) != 1 or (fixed_subject and selected_subjects != {fixed_subject}):
                form.add_error("questions", "Select questions from only one matching subject.")
            else:
                selected_ids = {q.pk for q in selected}
                ordered_ids = [pk for pk in existing_ids if pk in selected_ids]
                ordered_ids += [q.pk for q in selected if q.pk not in ordered_ids]
                with transaction.atomic():
                    question_set.title = form.cleaned_data["title"]
                    question_set.save(update_fields=["title"])
                    question_set.items.exclude(question_id__in=ordered_ids).delete()
                    current = {item.question_id: item for item in question_set.items.all()}
                    for index, pk in enumerate(ordered_ids):
                        if pk in current:
                            item = current[pk]
                            if item.order != index:
                                item.order = index
                                item.save(update_fields=["order"])
                        else:
                            question_set.items.create(question_id=pk, order=index)
                messages.success(request, "Assessment updated. Existing submissions are retained.")
                return redirect("home")
    available_questions = list(form.fields["questions"].queryset.order_by("id"))
    question_subjects = {q.pk: q.subject for q in available_questions}
    subject_label = subject_choices.get(fixed_subject, "Mixed" if mixed_subjects else "Select a subject")
    return render(request, "assessments/teacher_edit_set.html", {
        "form": form, "question_set": question_set,
        "subject_label": subject_label, "fixed_subject": fixed_subject,
        "mixed_subjects": mixed_subjects, "question_subjects": question_subjects,
    })


def teacher_set_created(request, public_id):
    question_set = get_object_or_404(QuestionSet, public_id=public_id)
    student_url = request.build_absolute_uri(reverse("student_take_set", args=[public_id]))
    return render(request, "assessments/teacher_set_created.html", {
        "question_set": question_set,
        "student_url": student_url,
    })



def teacher_question_bank(request):
    questions = Question.objects.filter(
        question_type__in=[Question.Type.MAP_MIXED, Question.Type.MAP_PROTRACTOR, Question.Type.MAP_ARRAY_INPUT, Question.Type.MAP_IMAGE_CHOICE, Question.Type.MAP_NUMBER_SYMBOL, Question.Type.MATHLIVE, Question.Type.MULTIPLE_CHOICE, Question.Type.MULTI_SELECT, Question.Type.YES_NO_MATRIX, Question.Type.GRID_LINE_DRAWING, Question.Type.EQUATION_BUILDER, Question.Type.NUMBER_LINE_DRAG, Question.Type.DRAG_DROP_IMAGE, Question.Type.PASSAGE_SENTENCE_SELECT, Question.Type.PASSAGE_TWO_PART, Question.Type.PASSAGE_EVENT_ORDER, Question.Type.PASSAGE_CHOICE, Question.Type.PASSAGE_MULTI]
    ).prefetch_related("choices").order_by("-id")
    return render(request, "assessments/teacher_question_bank.html", {"questions": questions})

def _choice_formset(question, data=None):
    fs = ChoiceFormSet(data=data, instance=question, prefix="choices")
    if not data:
        for i, f in enumerate(fs.forms):
            if f.instance.pk:
                if question.question_type == Question.Type.YES_NO_MATRIX:
                    try:
                        matrix_expected = json.loads(question.correct_answer or "{}")
                    except json.JSONDecodeError:
                        matrix_expected = {}
                    f.fields["is_correct"].initial = bool(matrix_expected.get(f.instance.value, False))
                elif question.question_type == Question.Type.MULTI_SELECT:
                    try:
                        f.fields["is_correct"].initial = f.instance.value in json.loads(question.correct_answer or "[]")
                    except json.JSONDecodeError:
                        f.fields["is_correct"].initial = False
                else:
                    f.fields["is_correct"].initial = f.instance.value == question.correct_answer
            else:
                f.fields["order"].initial = i
                f.fields["value"].initial = f"choice_{i+1}"
    return fs

def _validate_mc(form, fs):
    nonblank, correct = 0, 0
    for cf in fs.forms:
        if cf.cleaned_data and not cf.cleaned_data.get("DELETE") and (cf.cleaned_data.get("text") or "").strip():
            nonblank += 1
            correct += bool(cf.cleaned_data.get("is_correct"))
    qtype = form.cleaned_data.get("question_type")
    if nonblank < 2:
        form.add_error(None, "Choice questions need at least two answer choices.")
        return False
    if qtype == Question.Type.MULTIPLE_CHOICE and correct != 1:
        form.add_error(None, "Select exactly one correct answer.")
        return False
    if qtype == Question.Type.MULTI_SELECT and correct < 1:
        form.add_error(None, "Select at least one correct answer.")
        return False
    # Yes/No Matrix uses checked = Yes and unchecked = No, so zero checked rows is valid.
    return True

@transaction.atomic
def _save_question(form, fs):
    q = form.save(commit=False)
    previous_config = dict(q.drag_config or {})
    q.drag_config = {}
    if q.question_type == Question.Type.DRAG_DROP_IMAGE:
        labels = form.cleaned_data.get("parsed_drag_values") or ["(-2,-1)", "(-2,1)", "(2,-1)", "(2,1)"]
        old_choices = previous_config.get("choices") or []
        default_ids = ["neg_neg", "neg_pos", "pos_neg", "pos_pos"]
        choices = []
        for index, label in enumerate(labels):
            old = old_choices[index] if index < len(old_choices) and isinstance(old_choices[index], dict) else {}
            choices.append({"id": str(old.get("id") or default_ids[index]), "label": label})
        old_correct = previous_config.get("correct") or {}
        default_correct = {"neg_neg":"q3", "neg_pos":"q2", "pos_neg":"q4", "pos_pos":"q1"}
        q.drag_config = {
            **previous_config,
            "image": "assessments/coordinate-plane.svg",
            "choices": choices,
            "correct": old_correct if old_correct else {c["id"]: default_correct[default_ids[i]] for i, c in enumerate(choices)},
        }
    if q.question_type == Question.Type.MAP_MIXED:
        c = form.cleaned_data
        q.drag_config = {"directions": c.get("mixed_directions") or "Use the information to answer the questions.", "description": c.get("mixed_description") or "", "image": previous_config.get("image", ""), "mixed_choices": c["parsed_mixed_choices"], "numeric_prompt": c["mixed_numeric_prompt"], "numeric_answer": c["mixed_numeric_answer"], "correct_choice": c["mixed_correct_choice"]}
        q.correct_answer = json.dumps([str(c["mixed_correct_choice"]), str(c["mixed_numeric_answer"])])
        q.save()
        if c.get("mixed_image"):
            q.drag_config["image"] = _map_upload_image(c["mixed_image"], q.pk, "mixed")
    if q.question_type in (Question.Type.MAP_ARRAY_INPUT, Question.Type.MAP_PROTRACTOR):
        q.drag_config = {"directions": form.cleaned_data.get("map_directions") or "Use the information to answer the question.", "description": form.cleaned_data.get("map_description") or "", "image": previous_config.get("image", "")}
        q.save()
        upload = form.cleaned_data.get("map_array_image")
        if upload:
            q.drag_config["image"] = _map_upload_image(upload, q.pk, "array")
    if q.question_type == Question.Type.MAP_NUMBER_SYMBOL:
        q.drag_config = {"directions": form.cleaned_data.get("map_directions") or "Use the information to answer the question.", "description": form.cleaned_data.get("map_description") or "", "tokens": list((previous_config.get("tokens") or ["12", "13", "14", "15", "16", "17", "18", "19", "$", "¢"]))}
    if q.question_type == Question.Type.MAP_IMAGE_CHOICE:
        q.correct_answer = (form.cleaned_data.get("correct_answer") or "").upper()
        q.drag_config = {"directions": form.cleaned_data.get("map_directions") or "Use the information to answer the question.", "description": form.cleaned_data.get("map_description") or "", "images": dict(previous_config.get("images", {}))}
        q.save()
        for letter in "ABCDE":
            upload = form.cleaned_data.get("map_image_" + letter.lower())
            if upload:
                q.drag_config["images"][letter] = _map_upload_image(upload, q.pk, letter)
    if q.question_type == Question.Type.PASSAGE_SENTENCE_SELECT:
        sentence_lines = [x.strip() for x in (form.cleaned_data.get("selectable_sentences") or "").splitlines() if x.strip()]
        sentences = [x[1:].strip() if x.startswith("*") else x for x in sentence_lines]
        q.correct_answer = json.dumps([i for i,x in enumerate(sentence_lines) if x.startswith("*")])
        q.drag_config = {"passage": form.cleaned_data.get("passage_text") or "", "sentences": sentences}
    elif q.question_type == Question.Type.PASSAGE_TWO_PART:
        def parse_choices(raw):
            out=[]
            for line in (raw or "").splitlines():
                line=line.strip()
                if not line: continue
                correct=line.startswith("*")
                out.append({"text":line[1:].strip() if correct else line, "correct":correct})
            return out
        a_choices=parse_choices(form.cleaned_data.get("part_a_choices")); b_choices=parse_choices(form.cleaned_data.get("part_b_choices"))
        q.correct_answer = json.dumps({"a": next((i for i,c in enumerate(a_choices) if c["correct"]), -1), "b": next((i for i,c in enumerate(b_choices) if c["correct"]), -1)})
        q.drag_config = {
            "passage": form.cleaned_data.get("passage_text") or "",
            "part_a":{"prompt":form.cleaned_data.get("part_a_prompt") or "", "choices":a_choices},
            "part_b":{"prompt":form.cleaned_data.get("part_b_prompt") or "", "choices":b_choices},
        }
    q.save()
    if q.question_type in [Question.Type.MULTIPLE_CHOICE, Question.Type.MULTI_SELECT, Question.Type.YES_NO_MATRIX]:
        kept, correct_values = [], []
        for i, cf in enumerate(fs.forms):
            if not cf.cleaned_data or cf.cleaned_data.get("DELETE"):
                continue
            text = (cf.cleaned_data.get("text") or "").strip()
            if not text:
                continue
            c = cf.save(commit=False)
            c.question = q
            c.order = i
            c.value = c.value or f"choice_{i+1}"
            c.save()
            kept.append(c.id)
            if cf.cleaned_data.get("is_correct"):
                correct_values.append(c.value)
        q.choices.exclude(id__in=kept).delete()
        
        if q.question_type == Question.Type.MULTI_SELECT:
            q.correct_answer = json.dumps(correct_values)
        elif q.question_type == Question.Type.YES_NO_MATRIX:
            # For matrix authoring, a checked Correct box means Yes; unchecked means No.
            q.correct_answer = json.dumps({c.value: (c.value in correct_values) for c in q.choices.filter(id__in=kept)})
        else:
            q.correct_answer = correct_values[0] if correct_values else ""
        q.save(update_fields=["correct_answer"])
    else:
        q.choices.all().delete()
    return q

def teacher_question_create(request):
    q = Question(question_type=Question.Type.MATHLIVE, is_active=True)
    form = TeacherQuestionForm(request.POST or None, request.FILES or None, instance=q)
    fs = _choice_formset(q, request.POST if request.method == "POST" else None)
    if request.method == "POST":
        fs_ok = fs.is_valid()
        if form.is_valid() and fs_ok:
            if form.cleaned_data["question_type"] not in [Question.Type.MULTIPLE_CHOICE, Question.Type.MULTI_SELECT, Question.Type.YES_NO_MATRIX] or _validate_mc(form, fs):
                try:
                    _save_question(form, fs)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("Question save or S3 upload failed")
                    form.add_error(None, "Unable to save image. Verify AWS S3 settings, permissions and image format.")
                else:
                    messages.success(request, "Question added to the Question Bank.")
                    return redirect("teacher_question_bank")
    return render(request, "assessments/teacher_question_form.html", {"form":form,"choice_formset":fs,"page_title":"Add New Question","submit_label":"Save Question", "map_image_fields": [(x, form["map_image_"+x.lower()]) for x in "ABCDE"]})

def teacher_question_edit(request, pk):
    q = get_object_or_404(Question, pk=pk, question_type__in=[Question.Type.MAP_MIXED, Question.Type.MAP_PROTRACTOR, Question.Type.MAP_ARRAY_INPUT, Question.Type.MAP_NUMBER_SYMBOL, Question.Type.MAP_IMAGE_CHOICE, Question.Type.MATHLIVE, Question.Type.MULTIPLE_CHOICE, Question.Type.MULTI_SELECT, Question.Type.YES_NO_MATRIX, Question.Type.GRID_LINE_DRAWING, Question.Type.EQUATION_BUILDER, Question.Type.NUMBER_LINE_DRAG, Question.Type.DRAG_DROP_IMAGE, Question.Type.PASSAGE_SENTENCE_SELECT, Question.Type.PASSAGE_TWO_PART, Question.Type.PASSAGE_EVENT_ORDER, Question.Type.PASSAGE_CHOICE, Question.Type.PASSAGE_MULTI])
    form = TeacherQuestionForm(request.POST or None, request.FILES or None, instance=q)
    fs = _choice_formset(q, request.POST if request.method == "POST" else None)
    if request.method == "POST":
        fs_ok = fs.is_valid()
        if form.is_valid() and fs_ok:
            if form.cleaned_data["question_type"] not in [Question.Type.MULTIPLE_CHOICE, Question.Type.MULTI_SELECT, Question.Type.YES_NO_MATRIX] or _validate_mc(form, fs):
                try:
                    _save_question(form, fs)
                except Exception:
                    import logging
                    logging.getLogger(__name__).exception("Question save or S3 upload failed")
                    form.add_error(None, "Unable to save image. Verify AWS S3 settings, permissions and image format.")
                else:
                    messages.success(request, "Question updated.")
                    return redirect("teacher_question_bank")
    return render(request, "assessments/teacher_question_form.html", {"form":form,"choice_formset":fs,"page_title":"Edit Question","submit_label":"Save Changes","question":q, "map_image_fields": [(x, form["map_image_"+x.lower()]) for x in "ABCDE"], "map_existing_images": _map_signed_images(q) if q.question_type == Question.Type.MAP_IMAGE_CHOICE else {}, "map_array_image_url": _map_signed_array_image(q) if q.question_type in (Question.Type.MAP_PROTRACTOR, Question.Type.MAP_ARRAY_INPUT, Question.Type.MAP_MIXED) else ""})

def teacher_question_delete(request, pk):
    q = get_object_or_404(Question, pk=pk, question_type__in=[Question.Type.MAP_MIXED, Question.Type.MAP_PROTRACTOR, Question.Type.MAP_ARRAY_INPUT, Question.Type.MAP_NUMBER_SYMBOL, Question.Type.MAP_IMAGE_CHOICE, Question.Type.MATHLIVE, Question.Type.MULTIPLE_CHOICE, Question.Type.MULTI_SELECT, Question.Type.YES_NO_MATRIX, Question.Type.GRID_LINE_DRAWING, Question.Type.EQUATION_BUILDER, Question.Type.NUMBER_LINE_DRAG, Question.Type.DRAG_DROP_IMAGE, Question.Type.PASSAGE_SENTENCE_SELECT, Question.Type.PASSAGE_TWO_PART, Question.Type.PASSAGE_EVENT_ORDER, Question.Type.PASSAGE_CHOICE, Question.Type.PASSAGE_MULTI])
    if request.method == "POST":
        if q.questionsetitem_set.exists() or q.answer_set.exists():
            q.is_active = False
            q.save(update_fields=["is_active"])
            messages.info(request, "This question has assessment/history data, so it was archived instead of permanently deleted.")
        else:
            q.delete()
            messages.success(request, "Question deleted.")
        return redirect("teacher_question_bank")
    return render(request, "assessments/teacher_question_delete.html", {"question":q})


@ensure_csrf_cookie
def teacher_explain_set(request, public_id):
    question_set = get_object_or_404(
        QuestionSet.objects.prefetch_related(
            "items__question__choices",
            "items__question__free_annotations",
        ),
        public_id=public_id,
    )
    items = list(question_set.items.all())
    # Each question has three persistent teaching notes. Preserve existing notes.
    for item in items:
        question = item.question
        existing = list(question.free_annotations.all())
        # Remove only the exact old sample text; preserve teachers' real notes.
        old_samples = {"Add your overall explanation here...", "Highlight the key concept or strategy...", "Add a teaching tip or follow-up question..."}
        for note in existing:
            if note.text in old_samples:
                note.text = ""
                note.save(update_fields=["text"])
        defaults = [
            ("", -99.0, -99.0),
            ("", -99.0, -99.0),
            ("", -99.0, -99.0),
        ]
        for text_value, x, y in defaults[len(existing):]:
            FreeAnnotation.objects.create(question=question, text=text_value, x=x, y=y)
    # Refresh prefetched notes after creating defaults.
    question_set = QuestionSet.objects.prefetch_related("items__question__free_annotations").get(pk=question_set.pk)
    items = list(question_set.items.all())
    return render(request, "assessments/teacher_explain_set.html", {
        "question_set": question_set,
        "items": items,
        "map_explanation": bool(items) and all(item.question.subject == "math_map" for item in items),
    })


@require_POST
def teacher_free_annotation_create(request, question_id):
    question = get_object_or_404(Question, pk=question_id)
    try:
        payload = json.loads(request.body.decode("utf-8"))
        text = str(payload.get("text", "")).strip()
        x = max(-0.45, min(1.0, float(payload.get("x", 0.5))))
        y = max(0.0, min(1.0, float(payload.get("y", 0.5))))
    except (ValueError, TypeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid annotation data."}, status=400)
    if not text:
        return JsonResponse({"ok": False, "error": "Annotation text cannot be blank."}, status=400)
    note = FreeAnnotation.objects.create(question=question, text=text, x=x, y=y)
    return JsonResponse({"ok": True, "id": note.id, "text": note.text, "x": note.x, "y": note.y})


@require_POST
def teacher_free_annotation_update(request, annotation_id):
    note = get_object_or_404(FreeAnnotation, pk=annotation_id)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except json.JSONDecodeError:
        return JsonResponse({"ok": False, "error": "Invalid annotation data."}, status=400)
    if "text" in payload:
        text = str(payload["text"]).strip()
        note.text = text
    if "x" in payload:
        note.x = max(-5.0, min(5.0, float(payload["x"])))
    if "y" in payload:
        note.y = max(-5.0, min(5.0, float(payload["y"])))
    note.save()
    return JsonResponse({"ok": True, "id": note.id, "text": note.text, "x": note.x, "y": note.y})


@require_POST
def teacher_free_annotation_delete(request, annotation_id):
    note = get_object_or_404(FreeAnnotation, pk=annotation_id)
    note.delete()
    return JsonResponse({"ok": True})

def normalize_numeric(value):
    cleaned = value.strip().replace("\\cdot", "*").replace(" ", "")
    # Accept plain numbers and simple decimal strings for this prototype.
    if re.fullmatch(r"[-+]?\d+(\.\d+)?", cleaned):
        try:
            return Decimal(cleaned)
        except InvalidOperation:
            return None
    return None


def answer_is_correct(question, submitted):
    if question.question_type == Question.Type.MAP_MIXED:
        try:
            choice, number = json.loads(submitted)
            cfg = question.drag_config
            return str(choice) == str(cfg["correct_choice"]) and Decimal(str(number)) == Decimal(str(cfg["numeric_answer"]))
        except (ValueError, TypeError, InvalidOperation, KeyError):
            return False
    if question.question_type in (Question.Type.MAP_ARRAY_INPUT, Question.Type.MAP_PROTRACTOR):
        return submitted.strip() == question.correct_answer.strip()
    if question.question_type == Question.Type.MAP_NUMBER_SYMBOL:
        try:
            values = json.loads(submitted)
            return isinstance(values, list) and len(values) == 2 and "".join(str(x) for x in values) == question.correct_answer.strip()
        except (TypeError, ValueError):
            return False

    if question.question_type in [Question.Type.PASSAGE_SENTENCE_SELECT, Question.Type.PASSAGE_TWO_PART, Question.Type.PASSAGE_EVENT_ORDER, Question.Type.PASSAGE_CHOICE, Question.Type.PASSAGE_MULTI]:
        try:
            return json.loads(submitted) == json.loads(question.correct_answer or "null")
        except (TypeError, json.JSONDecodeError, AttributeError):
            return False
    if question.question_type == Question.Type.NUMBER_LINE_DRAG:
        try:
            payload = json.loads(submitted)
            expected = json.loads(question.correct_answer or "{}")
            return payload == expected
        except (TypeError, json.JSONDecodeError, AttributeError):
            return False
    if question.question_type == Question.Type.EQUATION_BUILDER:
        try:
            payload = json.loads(submitted)
            expected = json.loads(question.correct_answer or "{}")
            return payload == expected
        except (TypeError, json.JSONDecodeError, AttributeError):
            return False
    if question.question_type == Question.Type.GRID_LINE_DRAWING:
        # Open-response drawing item: preserve the vector answer for teacher review.
        # It is intentionally not auto-scored yet.
        try:
            payload = json.loads(submitted)
            return False if not payload.get("lines") else False
        except (TypeError, json.JSONDecodeError, AttributeError):
            return False
    if question.question_type == Question.Type.YES_NO_MATRIX:
        try:
            submitted_values = json.loads(submitted)
            expected_values = json.loads(question.correct_answer or "{}")
            normalized = {str(k): str(v).lower() == "yes" for k, v in submitted_values.items()}
            expected = {str(k): bool(v) for k, v in expected_values.items()}
            return normalized == expected
        except (TypeError, json.JSONDecodeError, AttributeError):
            return False
    if question.question_type == Question.Type.MULTI_SELECT:
        try:
            submitted_values = json.loads(submitted)
            expected_values = json.loads(question.correct_answer or "[]")
            return sorted(submitted_values) == sorted(expected_values)
        except (TypeError, json.JSONDecodeError):
            return False
    if question.question_type == Question.Type.DRAG_DROP_IMAGE:
        try:
            placements = json.loads(submitted)
        except (TypeError, json.JSONDecodeError):
            return False
        expected = question.drag_config.get("correct", {})
        return placements == expected
    if question.question_type == Question.Type.MAP_IMAGE_CHOICE:
        return submitted.strip().upper() == question.correct_answer.strip().upper()
    if question.question_type == Question.Type.MATHLIVE:
        submitted_number = normalize_numeric(submitted)
        correct_number = normalize_numeric(question.correct_answer)
        if submitted_number is not None and correct_number is not None:
            return submitted_number == correct_number
    return submitted.strip().lower() == question.correct_answer.strip().lower()


@xframe_options_sameorigin
def student_take_set(request, public_id):
    question_set = get_object_or_404(
        QuestionSet.objects.prefetch_related("items__question__choices"),
        public_id=public_id,
    )
    items = list(question_set.items.all())
    map_array_images = {item.question_id: _map_signed_array_image(item.question) for item in items if item.question.question_type in (Question.Type.MAP_PROTRACTOR, Question.Type.MAP_ARRAY_INPUT, Question.Type.MAP_MIXED)}
    map_images = {item.question_id if hasattr(item, "question_id") else item.question.id: _map_signed_images(item.question) for item in items if item.question.question_type == Question.Type.MAP_IMAGE_CHOICE}

    if request.method == "POST":
        missing = [item.question.id for item in items if not request.POST.get(f"answer_{item.question.id}", "").strip()]
        if missing:
            messages.error(request, "Please answer every question before submitting.")
            return render(request, "assessments/student_take_set.html", {"question_set": question_set, "items": items, "map_images": map_images, "map_array_images": map_array_images})

        with transaction.atomic():
            submission = Submission.objects.create(question_set=question_set, student_name="")
            for item in items:
                question = item.question
                value = request.POST.get(f"answer_{question.id}", "").strip()
                Answer.objects.create(
                    submission=submission,
                    question=question,
                    answer_text=value,
                    is_correct=answer_is_correct(question, value),
                )
        return redirect("submission_complete", submission_id=submission.id)

    return render(request, "assessments/student_take_set.html", {"question_set": question_set, "items": items, "map_images": map_images, "map_array_images": map_array_images})


def submission_complete(request, submission_id):
    submission = get_object_or_404(
        Submission.objects.select_related("question_set"),
        id=submission_id,
    )
    return render(request, "assessments/submission_complete.html", {
        "submission": submission,
    })


@require_POST
def teacher_delete_set(request, public_id):
    question_set = get_object_or_404(QuestionSet, public_id=public_id)
    question_set.delete()
    return redirect("home")


def teacher_set_results(request, public_id):
    question_set = get_object_or_404(
        QuestionSet.objects.prefetch_related(
            "items__question",
            "submissions__answers__question",
        ),
        public_id=public_id,
    )
    submissions = list(question_set.submissions.all().order_by("-submitted_at"))
    rows = []
    for submission in submissions:
        answers = list(submission.answers.all())
        rows.append({
            "submission": submission,
            "answers": answers,
            "score": sum(answer.is_correct for answer in answers),
            "total": len(answers),
        })
    return render(request, "assessments/teacher_set_results.html", {
        "question_set": question_set,
        "rows": rows,
    })


# Diagnostic-only S3 image upload. Staff login required; no database changes.
from django.contrib.admin.views.decorators import staff_member_required
from django.conf import settings
from uuid import uuid4
import os

@staff_member_required
@ensure_csrf_cookie
def teacher_s3_upload_test(request):
    result = None
    error = None
    if request.method == "POST":
        upload = request.FILES.get("image")
        allowed = {"image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif", "image/webp": ".webp"}
        if not upload:
            error = "Please select an image."
        elif upload.content_type not in allowed:
            error = "Only JPEG, PNG, GIF, and WebP images are supported."
        elif upload.size > 5 * 1024 * 1024:
            error = "Image must be 5 MB or smaller."
        elif not os.getenv("AWS_STORAGE_BUCKET_NAME"):
            error = "Missing AWS_STORAGE_BUCKET_NAME environment variable."
        else:
            try:
                import boto3
                from botocore.config import Config
                bucket = os.environ["AWS_STORAGE_BUCKET_NAME"]
                key = f"questions/s3-test/{uuid4().hex}{allowed[upload.content_type]}"
                client = boto3.client(
                    "s3",
                    region_name=settings.AWS_S3_REGION_NAME,
                    config=Config(
                        signature_version="s3v4",
                        s3={"addressing_style": "virtual"},
                    ),
                )
                client.upload_fileobj(upload, bucket, key, ExtraArgs={"ContentType": upload.content_type})
                url = client.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=600)
                result = {"bucket": bucket, "key": key, "url": url}
            except Exception as exc:
                # Avoid disclosing AWS request details or credentials to browser.
                import logging
                logging.getLogger(__name__).exception("S3 upload test failed")
                error = "S3 upload failed. Check server logs, AWS credentials, region, bucket and IAM permissions."
    return render(request, "assessments/s3_upload_test.html", {"result": result, "error": error})


def _map_upload_image(upload, question_id, letter):
    """Private S3 object; only the key is stored, never a temporary URL."""
    import boto3
    from botocore.config import Config
    import os
    from uuid import uuid4
    from django.conf import settings
    from django.core.exceptions import ValidationError
    allowed = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
    if upload.content_type not in allowed or upload.size > 5 * 1024 * 1024:
        raise ValidationError("Images must be JPEG, PNG, WebP or GIF, up to 5 MB.")
    bucket = os.getenv("AWS_STORAGE_BUCKET_NAME")
    if not bucket:
        raise ValidationError("AWS_STORAGE_BUCKET_NAME is missing. Configure S3 first.")
    client = boto3.client("s3", region_name=settings.AWS_S3_REGION_NAME,
                          config=Config(signature_version="s3v4", s3={"addressing_style":"virtual"}))
    key = f"questions/map/{question_id}/{letter}-{uuid4().hex}{allowed[upload.content_type]}"
    client.upload_fileobj(upload, bucket, key, ExtraArgs={"ContentType": upload.content_type})
    return key

def _map_signed_array_image(question):
    import os
    from django.conf import settings
    key = (question.drag_config or {}).get("image")
    bucket = os.getenv("AWS_STORAGE_BUCKET_NAME")
    if not key or not bucket:
        return ""
    import boto3
    from botocore.config import Config
    client = boto3.client("s3", region_name=settings.AWS_S3_REGION_NAME,
                          config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
    return client.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": key}, ExpiresIn=3600)

def _map_signed_images(question):
    import os
    from django.conf import settings
    keys = (question.drag_config or {}).get("images", {})
    bucket = os.getenv("AWS_STORAGE_BUCKET_NAME")
    if not keys or not bucket:
        return {}
    import boto3
    from botocore.config import Config
    client = boto3.client("s3", region_name=settings.AWS_S3_REGION_NAME,
                          config=Config(signature_version="s3v4", s3={"addressing_style":"virtual"}))
    return {letter: client.generate_presigned_url("get_object", Params={"Bucket":bucket,"Key":key}, ExpiresIn=3600) for letter,key in keys.items()}
