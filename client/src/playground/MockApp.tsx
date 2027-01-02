import { useState } from "react";
import { ClientSurface } from "../App";
import { EDITOR_DEMO_DECKS, getDemoMessages, getDemoView } from "../demo";
import { useDeckdSocket } from "../socket";
import { useClient } from "../use-client";
import { PlaygroundAppSwitcher } from "./PlaygroundAppSwitcher";
import { usePlaygroundDaemon } from "./usePlaygroundDaemon";

export default function MockApp() {
  const [fixture] = useState(getDemoMessages);
  const [playground] = useState(() => new URLSearchParams(window.location.search).has("playground"));
  const demo = fixture.length > 0;
  const { client, dispatch, onMessage } = useClient();
  // A pinned ?deck= or an unknown demo still needs the real connection.
  const socket = useDeckdSocket(onMessage, { enabled: !demo && !playground });
  const mock = usePlaygroundDaemon(onMessage, {
    enabled: demo || playground,
    fixture: playground ? undefined : fixture,
  });
  // Mount with a deck so the live region doesn't announce the initial fixture as a change.
  if (demo && !client.deck) return null;
  return (
    <ClientSurface
      client={client}
      dispatch={dispatch}
      socket={playground ? mock : socket}
      initialView={getDemoView()}
      mockDecks={demo ? EDITOR_DEMO_DECKS : undefined}
      Switcher={playground ? PlaygroundAppSwitcher : undefined}
    />
  );
}
