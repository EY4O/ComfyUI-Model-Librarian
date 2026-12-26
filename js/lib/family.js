// Which models go with which: a model file's family (the base model it is made for) against the families of the models
// that the open workflow loads. No DOM (tested under Node).

// Families that share a LoRA format: a LoRA for one does something on the other. (Anima is built on Cosmos, and an
// Anima file can look like either.) Embeddings and ControlNets are only known to work across the SDXL ones.
const SDXL = { Illustrious: "SDXL", Pony: "SDXL", NoobAI: "SDXL" };
const KIN = { ...SDXL, "Flux Kontext": "Flux", Chroma: "Flux", Cosmos: "Anima" };

// Two families that can't go together. One that isn't known is never called wrong.
export const mismatch = (a, b, kin = KIN) => !!a && !!b && (kin[a] || a) !== (kin[b] || b);

// The Library's sections where the family decides whether a file does anything
export const FITTING = new Set(["loras", "embeddings", "controlnet"]);

// Not known to go together, and not known not to: Kolors has SDXL's build, so a LoRA for it looks like an SDXL one
const LIKE = { ...KIN, Kolors: "SDXL" };

// bases: [{ name, family, family_sure }], the models of the open workflow. -> 2: made for one of them, 1: made for a relative
// of one, 0: certainly for neither, null: can't be told, because its base model or one of the workflow's isn't known or is
// only a guess (family_sure: false, see detect in basemodel.py)
export function closeness(e, bases) {
  const known = familiesOf(bases);
  if (!e.family || !known.length) return null;
  if (known.includes(e.family)) return 2;
  if (known.some((f) => !mismatch(e.family, f, e.section === "loras" ? KIN : SDXL))) return 1;
  return e.family_sure === false || bases.some((b) => !b.family || b.family_sure === false) || known.some((f) => !mismatch(e.family, f, LIKE)) ? null : 0;
}

export const familiesOf = (bases) => [...new Set((bases || []).map((b) => b.family).filter(Boolean))];

// "Flux", "Flux and Wan"
export const listed = (names) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`);

// What to say about a LoRA that fits none of the workflow's models, "" when it fits or that isn't certain
export function misfit(e, bases) {
  if (closeness(e, bases) !== 0) return "";
  const n = familiesOf(bases);
  return `Made for ${e.family}. This workflow's model${bases.length > 1 ? "s are" : " is"} ${listed(n)}, so it most likely does nothing.`;
}
