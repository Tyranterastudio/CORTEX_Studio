/** Edits the common part of JSON Schema as fields, and leaves every other keyword as it was. */

export type Schema = Record<string, unknown>;

export const TYPES = [
  ["string", "Text"],
  ["number", "Number"],
  ["integer", "Whole number"],
  ["boolean", "True or false"],
  ["object", "Object"],
  ["array", "List"],
] as const;
export type SchemaType = (typeof TYPES)[number][0];

export interface Property {
  name: string;
  schema: Schema;
  required: boolean;
}

const EDITED: Record<SchemaType, readonly string[]> = {
  string: ["enum"],
  number: ["minimum", "maximum"],
  integer: ["minimum", "maximum"],
  boolean: [],
  object: ["properties", "required", "additionalProperties"],
  array: ["items"],
};

export function isSchema(value: unknown): value is Schema {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const optional = (value: unknown, check: (value: unknown) => boolean) => value === undefined || check(value);
const isStrings = (value: unknown) => Array.isArray(value) && value.every((v) => typeof v === "string");
// Shown as one comma-separated line, so values that would not survive that stay in the JSON view.
const isChoices = (value: unknown) => isStrings(value) && (value as string[]).every((v) => v !== "" && v === v.trim() && !v.includes(","));
const isNumber = (value: unknown) => typeof value === "number";

/** The type, when the fields view can show this schema without hiding part of it. */
export function editableType(schema: Schema): SchemaType | null {
  const type = TYPES.find(([key]) => key === schema.type)?.[0];
  if (!type || !optional(schema.description, (d) => typeof d === "string")) return null;
  const fits = {
    string: () => optional(schema.enum, isChoices),
    number: () => optional(schema.minimum, isNumber) && optional(schema.maximum, isNumber),
    integer: () => optional(schema.minimum, isNumber) && optional(schema.maximum, isNumber),
    boolean: () => true,
    object: () => optional(schema.properties, (p) => isSchema(p) && Object.values(p).every(isSchema)) && optional(schema.required, isStrings),
    array: () => isSchema(schema.items),
  }[type]();
  return fits ? type : null;
}

/** Keywords the fields view keeps but does not show. */
export function otherKeywords(schema: Schema, type: SchemaType): string[] {
  return Object.keys(schema).filter((key) => key !== "type" && key !== "description" && !EDITED[type].includes(key));
}

/** Sets a keyword, or removes it when the value is undefined. */
export function withKeyword(schema: Schema, key: string, value: unknown): Schema {
  return Object.fromEntries(Object.entries({ ...schema, [key]: value }).filter(([, v]) => v !== undefined));
}

export function newSchema(type: SchemaType, description?: unknown): Schema {
  return {
    type,
    ...(typeof description === "string" ? { description } : {}),
    ...(type === "object" ? { properties: {}, required: [], additionalProperties: false } : {}),
    ...(type === "array" ? { items: { type: "string" } } : {}),
  };
}

export function propertiesOf(schema: Schema): Property[] {
  const required = Array.isArray(schema.required) ? schema.required : [];
  return Object.entries(isSchema(schema.properties) ? schema.properties : {}).map(([name, child]) => ({
    name,
    schema: isSchema(child) ? child : {},
    required: required.includes(name),
  }));
}

export function withProperties(schema: Schema, properties: Property[]): Schema {
  // Names that are required without being described are legal, so they are kept.
  const known = new Set(propertiesOf(schema).map((p) => p.name));
  const undescribed = (Array.isArray(schema.required) ? schema.required : []).filter((name) => !known.has(name));
  const required = [...properties.filter((p) => p.required).map((p) => p.name), ...undescribed];
  const next = { ...schema, properties: Object.fromEntries(properties.map((p) => [p.name, p.schema])) };
  return required.length || "required" in schema ? { ...next, required } : next;
}
