/* The customer's own page: only their chat, and nothing about the desk. */

import { useChat } from "../api/chat";
import { useGround, useTitle } from "../shared/ui";
import css from "./CustomerSide.module.css";
import { Phone } from "./Phone";

export default function ChatPage({ token }: { token: string }) {
  const handle = useChat(token);
  useGround("play");
  useTitle(handle.chat?.brand);
  return (
    <main className={css.alone}>
      <Phone handle={handle} alone />
    </main>
  );
}
