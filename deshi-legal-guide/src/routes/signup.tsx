import { createFileRoute } from "@tanstack/react-router";

import { AuthScreen } from "@/components/auth-screen";

export const Route = createFileRoute("/signup")({
  head: () => ({
    meta: [{ title: "Create Account — LexAI" }],
  }),
  component: () => <AuthScreen mode="signup" />,
});
