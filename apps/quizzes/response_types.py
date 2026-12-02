from decimal import Decimal, InvalidOperation, localcontext
import re

from apps.courses.models import sanitize_text


STRUCTURED_TYPES = {"shortanswer", "numerical", "matching", "cloze"}
CHOICE = "choice"
NUMBER = "numerical"
TEXT = "shortanswer"

CLOZE_ITEM = re.compile(r"(?<!\\)\{([0-9]{0,4}):([A-Z_]+):((?:\\.|[^{}\\])*)\}", re.DOTALL)
ESCAPES = re.compile(r"\\([~#{}:=\\])")


def number_value(value):
    if not re.fullmatch(r"[+-]?(?:[0-9]{1,40}(?:\.[0-9]{0,40})?|\.[0-9]{1,40})(?:[eE][+-]?[0-9]{1,2})?", value):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def option(value, credit="1", feedback="", tolerance="0"):
    fraction = number_value(str(credit))
    if not value or fraction is None or not -1 <= fraction <= 1:
        raise ValueError("Each answer needs a value and a credit fraction between -1 and 1.")
    return {"value": value, "fraction": str(fraction), "feedback": sanitize_text(feedback),
            "tolerance": str(tolerance)}


def part(kind, options, *, label="", weight=1, case_sensitive=False, shuffle=True):
    if not options or weight <= 0:
        raise ValueError("Each part needs answers and a positive weight.")
    if len(options) > 100:
        raise ValueError("Each part supports up to 100 answers.")
    if kind == NUMBER:
        for answer in options:
            tolerance = number_value(answer["tolerance"])
            if tolerance is None or tolerance < 0 or (
                answer["value"] != "*" and number_value(answer["value"]) is None
            ):
                raise ValueError("Enter numeric answers and non-negative tolerances.")
    return {"kind": kind, "options": options, "label": label, "weight": weight,
            "case_sensitive": case_sensitive, "shuffle": shuffle}


def matching_parts(pairs):
    choices = list(dict.fromkeys(right for _, right in pairs))
    prompts = [(left, right) for left, right in pairs if left]
    if len(prompts) < 2 or len(choices) < 2:
        raise ValueError("Matching requires at least two prompts and two different choices.")
    if len(prompts) > 100:
        raise ValueError("Matching supports up to 100 prompts.")
    return [part(CHOICE, [option(value, str(int(value == right))) for value in choices], label=left)
            for left, right in prompts]


def split_cloze(source, delimiter, maxsplit=None):
    result = []
    start = 0
    for token in re.finditer(r"\\.|.", source, re.DOTALL):
        if token[0] == delimiter:
            result.append(source[start:token.start()])
            start = token.end()
            if len(result) == maxsplit:
                break
    result.append(source[start:])
    return result


def cloze_parts(source):
    parts = []

    def replace(match):
        weight, name, body = match.groups()
        if name in {"SHORTANSWER", "SA", "MW", "SHORTANSWER_C", "SAC", "MWC"}:
            kind = TEXT
        elif name in {"NUMERICAL", "NM"}:
            kind = NUMBER
        elif name in {"MULTICHOICE", "MC", "MULTICHOICE_V", "MCV", "MULTICHOICE_H", "MCH",
                      "MULTICHOICE_S", "MCS", "MULTICHOICE_VS", "MCVS", "MULTICHOICE_HS", "MCHS"}:
            kind = CHOICE
        else:
            raise ValueError(f"Unsupported Cloze blank type: {name}.")
        choices = []
        for item in split_cloze(body, "~"):
            value, *feedback = split_cloze(item, "#", maxsplit=1)
            fraction = "0"
            if value.startswith("="):
                fraction, value = "1", value[1:]
            elif credit := re.match(r"%(-?[0-9]+(?:\.[0-9]+)?)%", value):
                fraction = str(Decimal(credit[1]) / 100)
                value = value[credit.end():]
            tolerance = "0"
            if kind == NUMBER and ":" in value:
                value, tolerance = value.rsplit(":", 1)
            choices.append(option(ESCAPES.sub(r"\1", value.strip()), fraction,
                                  ESCAPES.sub(r"\1", feedback[0]) if feedback else "", tolerance))
        parts.append(part(kind, choices, weight=int(weight or 1),
                          case_sensitive=name in {"SHORTANSWER_C", "SAC", "MWC"},
                          shuffle=name in {"MULTICHOICE_S", "MCS", "MULTICHOICE_VS", "MCVS",
                                           "MULTICHOICE_HS", "MCHS"}))
        if len(parts) > 100:
            raise ValueError("Cloze supports up to 100 blanks.")
        return f" [Blank {len(parts)}] "

    shown = CLOZE_ITEM.sub(replace, source)
    if not parts or re.search(r"\{[0-9]*:[A-Z_]+:", shown):
        raise ValueError("Enter complete Moodle Cloze blanks, such as {1:SHORTANSWER:=example}.")
    return shown, parts


def pattern_matches(pattern, value, case_sensitive):
    if not case_sensitive:
        pattern, value = pattern.casefold(), value.casefold()
    pieces = [piece.replace(r"\*", "*") for piece in split_cloze(pattern, "*")]
    if len(pieces) == 1:
        return value == pieces[0]
    if not value.startswith(pieces[0]) or not value.endswith(pieces[-1]):
        return False
    start, end = len(pieces[0]), len(value) - len(pieces[-1])
    for piece in pieces[1:-1]:
        index = value.find(piece, start, end)
        if index < 0:
            return False
        start = index + len(piece)
    return start <= end


def matching_option(spec, response):
    if not response:
        return None
    if spec["kind"] == CHOICE:
        return next((item for item in spec["options"] if item["id"] == response), None)
    numeric_response = number_value(response) if spec["kind"] == NUMBER else None
    if spec["kind"] == NUMBER and numeric_response is None:
        return None
    for item in spec["options"]:
        if spec["kind"] == TEXT:
            if pattern_matches(item["value"], response, spec["case_sensitive"]):
                return item
        else:
            if item["value"] == "*":
                return item
            with localcontext() as context:
                context.prec = 320
                if abs(numeric_response - number_value(item["value"])) <= Decimal(item["tolerance"]):
                    return item
    return None
