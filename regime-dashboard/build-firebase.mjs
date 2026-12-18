// Gera a versão Firebase Hosting (espelho 5199) em dist-firebase/.
// Carrega as credenciais VITE_FIREBASE_* de .env.production e ativa o modo
// Manual/Walls + Radar de Opções lendo do Firebase RTDB (public_5199/*).
// Uso: node build-firebase.mjs
import { build, loadEnv } from "vite";

process.env.NODE_ENV = "production";
const env = loadEnv("production", process.cwd(), "VITE_");
for (const [k, v] of Object.entries(env)) process.env[k] = v;
process.env.VITE_FIREBASE_MIRROR = "1";
process.env.VITE_API_BASE = "";
process.env.VITE_FORCE_WALLS_FLOW = "1";
process.env.VITE_MANUAL_ONLY = "1";

await build({
    mode: "production",
    build: { outDir: "dist-firebase", emptyOutDir: true, chunkSizeWarningLimit: 4000 },
    logLevel: "warn",
});
console.log("versão Firebase (espelho 5199) gerada em dist-firebase/");
