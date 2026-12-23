import { useEffect, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { getSessionId } from "@/lib/session";

/** Returns the authenticated Supabase user ID when signed in, or an anonymous browser session ID. */
export function useSessionId(): string {
  const { user } = useAuth();
  const [guestId, setGuestId] = useState("");

  useEffect(() => {
    setGuestId(getSessionId());
  }, []);

  return user?.id || guestId;
}
