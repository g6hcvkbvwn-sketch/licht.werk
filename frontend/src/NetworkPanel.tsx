import { useCallback, useEffect, useState } from "react";
import { getNetwork, getOlaSetup, saveNetwork } from "./api";
import type { NetworkStatus } from "./api";

export default function NetworkPanel() {
  const [status, setStatus] = useState<NetworkStatus | null>(null);
  const [ola, setOla] = useState<{ installed: boolean; running: boolean } | null>(null);
  const [ip, setIp] = useState("");
  const [universe, setUniverse] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [network, olaStatus] = await Promise.all([getNetwork(), getOlaSetup()]);
      setStatus(network);
      setOla(olaStatus);
      const selected = network.saved ?? network.active;
      setIp(selected?.interface_ip ?? network.suggested_interface_ip ?? "");
      setUniverse(selected ? String(selected.universe) :
        network.fixture_universes.length === 1 ? String(network.fixture_universes[0]) : "");
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const save = async () => {
    if (!ip.trim() || universe === "") {
      setError("Enter the Mac's Art-Net interface IP and select a universe.");
      return;
    }
    if (!window.confirm(
      `Save universe ${universe} for every LichtWerk fixture and the Mac interface ${ip.trim()}? ` +
      "Nothing changes until restart. The interface affects all OLA Art-Net universes. " +
      "Confirm the selected universe is not used by Resolume or another controller.",
    )) return;
    try {
      const next = await saveNetwork({ interface_ip: ip.trim(), universe: Number(universe) });
      setStatus(next);
      setError(null);
      setMessage("Saved. Restart LichtWerk to apply; output starts in blackout, and heads may move to rest.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setMessage(null);
    }
  };

  if (!status) return <p className={error ? "error-text" : "muted"}>{error ?? "Loading…"}</p>;

  return <section className="setup">
    <h2>Network and DMX</h2>
    {error && <div className="banner error" role="alert">{error}</div>}
    {message && <div className="banner ok">{message}</div>}
    {status.restart_required && <div className="banner error">Saved network settings need a restart.</div>}
    <p>OLA: <strong>{ola?.running ? "running" : ola?.installed ? "installed, not running" : "not installed"}</strong></p>
    <p>Configured real-output universes: <strong>{status.output_universes.join(", ") || "none"}</strong>
      {" · "}Fixture universes: <strong>{status.fixture_universes.join(", ") || "none"}</strong></p>
    {status.discovered_receivers !== null && <p>Discovered Art-Net receivers:{" "}
      <strong>{status.discovered_receivers.join(", ") || "none"}</strong></p>}
    {status.discovery_error && <p className="error-text">{status.discovery_error}</p>}
    <p className="muted">OLA discovers Art-Net receivers automatically. The Mac IP is selected here;
      discovery does not confirm fixture reception. Change the Mac’s actual network address in macOS.
      Check the Botex output and universe separately.</p>
    <label>Mac Art-Net interface IP{" "}
      <input value={ip} onChange={(e) => setIp(e.target.value)} placeholder="e.g. 2.0.0.1" />
    </label>
    <label> Lighting universe{" "}
      <select value={universe} onChange={(e) => setUniverse(e.target.value)}>
        <option value="">Select a universe</option>
        {Array.from({ length: 8 }, (_, value) => <option key={value} value={value}>{value}</option>)}
      </select>
    </label>
    <p className="muted">All patched fixtures move together; their addresses and saved scenes stay unchanged.
      The entire selected 512-channel universe is sent, including haze. Do not share it with Resolume.</p>
    <button type="button" onClick={() => void save()}>Save for restart</button>
  </section>;
}
