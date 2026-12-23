import { createFileRoute } from "@tanstack/react-router";

import { AuthScreen } from "@/components/auth-screen";

export const Route = createFileRoute("/login")({
  head: () => ({
    meta: [{ title: "Sign In — LexAI" }],
  }),
  component: () => <AuthScreen mode="login" />,
});
