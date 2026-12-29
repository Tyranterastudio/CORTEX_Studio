import type { HarnessConfig } from "@/api/client";
import { PathIssues, SelectField, TextField } from "../fields";
import { AddButton, freshName, ListItem, moveItem, replaceAt, useModule } from "./list";

type Models = HarnessConfig["models"];
type Category = Models["categories"][number];

const MOST = 8;

/** What the author wants to tell apart most often: how hard a request is. */
function byDifficulty(bindings: Models["bindings"]): Partial<Models> {
  const first = bindings[0]?.id ?? "primary";
  return {
    classifier: first,
    categories: [
      { name: "simple", description: "Greetings, short questions and anything one plain answer settles.", use: first },
      { name: "complex", description: "Several steps, comparing or weighing things up, calculations, code, or a long text to work through.", use: bindings[1]?.id ?? first },
    ],
    // The model for hard requests can also answer an easy one.
    default_category: "complex",
  };
}

/** The categories a model sorts requests into, and which model answers each. */
export function Categories() {
  const { value, patch } = useModule("models");
  const { bindings, categories, classifier, default_category } = value;
  const choices = (chosen: string | null) => [
    ...bindings.map((b) => [b.id, b.model ? `${b.id} (${b.model})` : b.id] as const),
    ...(chosen && !bindings.some((b) => b.id === chosen) ? [[chosen, `${chosen} (missing)`] as const] : []),
  ];
  const names = categories.map((c) => c.name);
  const listed = [...new Set([...names, ...(default_category ? [default_category] : [])])];
  const change = (index: number, changes: Partial<Category>) =>
    patch({
      categories: replaceAt(categories, index, changes),
      // A new name has to stay the default, if the old one was.
      ...(changes.name !== undefined && default_category === categories[index]?.name && { default_category: changes.name }),
    });
  return (
    <section className="block">
      <h3>Categories</h3>
      <p className="hint">The model that sorts reads the request and these descriptions, then picks one. It can only choose from this list.</p>
      <div className="grid">
        <SelectField
          path="models.classifier"
          label="Model that sorts"
          hint="A small, quick one is enough. It only answers if a category uses it."
          value={classifier ?? ""}
          options={[["", bindings.length ? "Choose a model" : "Add one above"], ...choices(classifier)]}
          onChange={(id) => patch({ classifier: id || null })}
        />
        <SelectField
          path="models.default_category"
          label="Default category"
          hint="Counts when sorting fails or the model is not sure. Its model also answers when the chosen one fails."
          value={default_category ?? ""}
          options={[["", categories.length ? "Choose a category" : "Add one below"], ...listed.map((n) => [n, names.includes(n) ? n || "Unnamed" : `${n} (missing)`] as const)]}
          onChange={(name) => patch({ default_category: name || null })}
        />
      </div>
      <PathIssues path="models.categories" />
      <ol className="items">
        {categories.map((category, index) => {
          const path = `models.categories[${index}]`;
          return (
            <ListItem
              key={index}
              title={category.name || "Unnamed category"}
              path={path}
              index={index}
              count={categories.length}
              onMove={(to) => patch({ categories: moveItem(categories, index, to) })}
              onRemove={() => patch({ categories: categories.filter((_, i) => i !== index) })}
            >
              <div className="grid">
                <TextField path={`${path}.name`} label="Category" code value={category.name} onChange={(name) => change(index, { name })} />
                <SelectField path={`${path}.use`} label="Answered by" value={category.use} options={choices(category.use)} onChange={(use) => change(index, { use })} />
              </div>
              <TextField path={`${path}.description`} label="Which requests belong here" lines={2} value={category.description} onChange={(description) => change(index, { description })} />
            </ListItem>
          );
        })}
      </ol>
      <div className="chips">
        {categories.length < MOST && (
          <AddButton
            onClick={() => patch({ categories: [...categories, { name: freshName("category", names), description: "", use: bindings[0]?.id ?? "primary" }] })}
          >
            Add category
          </AddButton>
        )}
        {categories.length === 0 && <AddButton onClick={() => patch(byDifficulty(bindings))}>Start with simple and complex</AddButton>}
      </div>
    </section>
  );
}
