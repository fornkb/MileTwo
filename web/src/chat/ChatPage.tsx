/* The customer's own page: only their chat, and nothing about the desk. */

import { useChat } from "../api/chat";
import css from "./CustomerSide.module.css";
import { Phone } from "./Phone";

export default function ChatPage({ token }: { token: string }) {
  return (
    <main className={css.alone}>
      <Phone handle={useChat(token)} />
    </main>
  );
}
