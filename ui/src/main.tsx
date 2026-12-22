import { ClerkProvider } from "@clerk/react";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./tokens.css";
import "./styles/app.css";
import "./styles/art.css";
import "./styles/flow.css";
import "./styles/landing.css";

const PUBLISHABLE_KEY =
  import.meta.env.VITE_CLERK_PUBLISHABLE_KEY ||
  import.meta.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ||
  "pk_test_Ym9zcy1wb2xsaXdvZy00MzI5LmNsZXJrLmFjY291bnRzLmRldiQ";

// Sign-in and account windows are drawn by Clerk; these are the tokens.css screen values.
const CLERK_LOOK = {
  variables: {
    colorPrimary: "#d6e0d0",
    colorPrimaryForeground: "#0c100e",
    colorBackground: "#171c1d",
    colorForeground: "#eaece6",
    colorMutedForeground: "#a1aaa5",
    colorNeutral: "#eaece6",
    colorInput: "#111516",
    colorInputForeground: "#eaece6",
    colorDanger: "#e4a89c",
    borderRadius: "6px",
  },
};

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ClerkProvider publishableKey={PUBLISHABLE_KEY} afterSignOutUrl="/" appearance={CLERK_LOOK}>
      <App />
    </ClerkProvider>
  </StrictMode>
);
