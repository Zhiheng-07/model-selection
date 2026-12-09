#!/usr/bin/env python3
"""纯 Python 3.8+ 标准库 JSON Schema 子集校验器。

支持子集：type (含严格区分 bool 与 int/number), const, enum, required,
properties, additionalProperties (bool 或子 schema), items, minItems,
maxItems, minLength, pattern, minimum, exclusiveMinimum, if/then。
另附 validate_pricing_intervals 核查左闭右开 [min, max) 区间合法性。
"""
import json
import re
import sys


def _check_type(val, expected):
    if isinstance(expected, list):
        return any(_check_type(val, t) for t in expected)
    if expected == "null":
        return val is None
    if expected == "boolean":
        return isinstance(val, bool)
    if expected == "integer":
        return isinstance(val, int) and not isinstance(val, bool)
    if expected == "number":
        return isinstance(val, (int, float)) and not isinstance(val, bool)
    if expected == "string":
        return isinstance(val, str)
    if expected == "array":
        return isinstance(val, list)
    if expected == "object":
        return isinstance(val, dict)
    return True


def _matches_if(instance, if_schema):
    return len(validate(instance, if_schema, "$if")) == 0


def validate(instance, schema, path="$"):
    errors = []
    if "type" in schema and not _check_type(instance, schema["type"]):
        errors.append(f"{path}: expected type {schema['type']}, got {type(instance).__name__}")
        return errors

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value {instance!r} not in enum {schema['enum']}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: string length {len(instance)} < minLength {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errors.append(f"{path}: string {instance!r} does not match pattern {schema['pattern']!r}")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            errors.append(f"{path}: {instance} < minimum {schema['minimum']}")
        if "exclusiveMinimum" in schema and instance <= schema["exclusiveMinimum"]:
            errors.append(f"{path}: {instance} <= exclusiveMinimum {schema['exclusiveMinimum']}")

    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            errors.append(f"{path}: array length {len(instance)} < minItems {schema['minItems']}")
        if "maxItems" in schema and len(instance) > schema["maxItems"]:
            errors.append(f"{path}: array length {len(instance)} > maxItems {schema['maxItems']}")
        if "items" in schema:
            for idx, item in enumerate(instance):
                errors.extend(validate(item, schema["items"], f"{path}[{idx}]"))

    if isinstance(instance, dict):
        for req_key in schema.get("required", []):
            if req_key not in instance:
                errors.append(f"{path}: missing required field {req_key!r}")

        props = schema.get("properties", {})
        add_prop = schema.get("additionalProperties", True)
        for key, val in instance.items():
            if key in props:
                errors.extend(validate(val, props[key], f"{path}.{key}"))
            elif add_prop is False:
                errors.append(f"{path}: unexpected field {key!r}")
            elif isinstance(add_prop, dict):
                errors.extend(validate(val, add_prop, f"{path}.{key}"))

        if "if" in schema and "then" in schema and _matches_if(instance, schema["if"]):
            errors.extend(validate(instance, schema["then"], path))

    return errors


def validate_pricing_intervals(model_doc):
    """核查 pricing.tiers[].when 中左闭右开区间 [min, max) 的语义合法性。"""
    errors = []
    tiers = (model_doc.get("pricing") or {}).get("tiers") or []
    for idx, tier in enumerate(tiers):
        when = tier.get("when") or {}
        for key in ("input_tokens", "output_tokens"):
            pair = when.get(key)
            if not isinstance(pair, list) or len(pair) != 2:
                continue
            lo, hi = pair
            if lo is None:
                errors.append(f"$.pricing.tiers[{idx}].when.{key}[0]: lower bound cannot be null")
            elif hi is not None and hi <= lo:
                errors.append(f"$.pricing.tiers[{idx}].when.{key}: invalid half-open interval [{lo}, {hi})")
    return errors


def validate_document(doc, schema, check_intervals=False):
    errors = validate(doc, schema)
    if check_intervals and not errors:
        errors.extend(validate_pricing_intervals(doc))
    return errors


def main():
    if len(sys.argv) != 3:
        print("用法: python3 schema_validate.py <schema.json> <data.json>", file=sys.stderr)
        sys.exit(2)
    with open(sys.argv[1], encoding="utf-8") as f:
        schema = json.load(f)
    with open(sys.argv[2], encoding="utf-8") as f:
        data = json.load(f)
    is_model = schema.get("title") == "ModelChannelEntry"
    errs = validate_document(data, schema, check_intervals=is_model)
    if errs:
        for e in errs:
            print(f"[ERROR] {e}", file=sys.stderr)
        sys.exit(1)
    print("OK")


if __name__ == "__main__":
    main()
