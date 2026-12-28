import base from "../../frontend/eslint.config.js";

// The compiler checks names in these files, and knows what Node has.
export default [...base, { files: ["**/*.mjs"], rules: { "no-undef": "off" } }];
