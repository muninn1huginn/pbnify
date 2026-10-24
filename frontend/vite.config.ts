import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const backend = process.env.PBNIFY_BACKEND ?? process.env.PBONICA_BACKEND ?? "http://127.0.0.1:8000";

/**
 * `import { IconX } from "@tabler/icons-react"` → that icon's own module. Through the package's index the build
 * parses all of its ~5 900 icons to keep the few dozen we use: two thirds of the build's modules and of its memory
 * (the CI runner's build was killed for it).
 */
function tablerIconsOneByOne(): Plugin {
  const named = /import\s*\{([^}]*)\}\s*from\s*["']@tabler\/icons-react["'];?/g;
  return {
    name: "tabler-icons-one-by-one",
    enforce: "pre",
    transform(code, id) {
      if (id.includes("node_modules") || !/\.[jt]sx?$/.test(id) || !code.includes("@tabler/icons-react")) return null;
      const out = code.replace(named, (_, names: string) =>
        names
          .split(",")
          .map((n) => n.trim())
          .filter(Boolean)
          .map((n) => {
            const [icon, local] = n.split(/\s+as\s+/);
            return `import ${local ?? icon} from "@tabler/icons-react/dist/esm/icons/${icon}.mjs";`;
          })
          .join("\n"),
      );
      return out === code ? null : { code: out, map: null };
    },
  };
}

export default defineConfig(({ command }) => ({
  plugins: [tablerIconsOneByOne(), react()],
  // In production Django serves index.html and whitenoise serves the assets under /static/.
  base: command === "build" ? "/static/" : "/",
  server: {
    host: "0.0.0.0",
    port: 5173,
    proxy: {
      "/api": backend,
      "/preview": backend,
      "/admin": backend,
      "/static/admin": backend,
    },
  },
}));
