/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Demo builds only: the account the sign-in form is filled with (set by docker compose, empty elsewhere). */
  readonly VITE_DEMO_LOGIN_EMAIL?: string;
  readonly VITE_DEMO_LOGIN_PASSWORD?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
