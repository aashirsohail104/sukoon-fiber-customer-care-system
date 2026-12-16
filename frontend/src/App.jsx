import { useCallback, useEffect, useState } from "react";
import { apiHealth, apiSession } from "./api.js";
import ChatView from "./ChatView.jsx";
import LoginView from "./LoginView.jsx";
import StaffView from "./StaffView.jsx";
import { BrandMark } from "./icons.jsx";

function isStaffRoute() {
  if (typeof window === "undefined") return false;
  return window.location.pathname.replace(/\/+$/, "") === "/staff";
}

export default function App() {
  if (isStaffRoute()) return <StaffView />;
  return <CustomerApp />;
}

function CustomerApp() {
  const [booting, setBooting] = useState(true);
  const [customer, setCustomer] = useState(null);
  const [health, setHealth] = useState("checking");
  const [notice, setNotice] = useState("");

  const refreshHealth = useCallback(async () => {
    try {
      await apiHealth();
      setHealth("online");
    } catch {
      setHealth("offline");
    }
  }, []);

  useEffect(() => {
    let alive = true;
    refreshHealth();
    const timer = window.setInterval(refreshHealth, 25000);
    apiSession()
      .then((data) => {
        if (alive && data && data.customer) setCustomer(data.customer);
      })
      .catch(() => {
        // 401 (no session yet) or an unreachable service: show the login view.
      })
      .finally(() => {
        if (alive) setBooting(false);
      });
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [refreshHealth]);

  const handleAuthenticated = (data) => {
    setNotice("");
    setCustomer(data.customer);
    refreshHealth();
  };

  const handleSignedOut = () => {
    setNotice("");
    setCustomer(null);
    refreshHealth();
  };

  const handleSessionExpired = () => {
    setCustomer(null);
    setNotice("Your session has ended. Please verify your phone number again.");
    refreshHealth();
  };

  if (booting) {
    return (
      <div className="boot-screen" role="status" aria-live="polite">
        <BrandMark size={46} />
        <span>Preparing your support desk…</span>
      </div>
    );
  }

  if (!customer) {
    return (
      <LoginView health={health} notice={notice} onAuthenticated={handleAuthenticated} />
    );
  }

  return (
    <ChatView
      key={customer.id}
      customer={customer}
      health={health}
      onSignedOut={handleSignedOut}
      onSessionExpired={handleSessionExpired}
    />
  );
}
