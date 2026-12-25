import type { ComponentType } from "react";
import type { Module } from "@/api/client";
import { BehaviourEditor } from "./BehaviourEditor";
import { ContextEditor } from "./ContextEditor";
import { GuardrailsEditor } from "./GuardrailsEditor";
import { InstructionsEditor } from "./InstructionsEditor";
import { ModelsEditor } from "./ModelsEditor";
import { OutputEditor } from "./OutputEditor";
import { EvaluationEditor, LimitsEditor, ObservabilityEditor, ReliabilityEditor } from "./PolicyEditors";
import { ToolsEditor } from "./ToolsEditor";

export const EDITORS: Record<Module, ComponentType> = {
  instructions: InstructionsEditor,
  context: ContextEditor,
  models: ModelsEditor,
  behaviour: BehaviourEditor,
  output: OutputEditor,
  tools: ToolsEditor,
  guardrails: GuardrailsEditor,
  reliability: ReliabilityEditor,
  limits: LimitsEditor,
  evaluation: EvaluationEditor,
  observability: ObservabilityEditor,
};
