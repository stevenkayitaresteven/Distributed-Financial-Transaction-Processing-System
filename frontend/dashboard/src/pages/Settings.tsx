import { RotateCcw, Settings as SettingsIcon } from "lucide-react";

import { statusSpec } from "@/components/ui/Badge";
import { Card, DescriptionList, PageHeader } from "@/components/ui/Card";
import { Button, Field, Segmented, Select } from "@/components/ui/controls";
import { Switch } from "@/components/ui/Switch";
import { CURRENCIES, formatDateTime, formatRelative } from "@/lib/format";
import { useTitle } from "@/lib/hooks";
import { useLive } from "@/lib/live";
import { useSystemHealth } from "@/lib/queries";
import { DEFAULT_SETTINGS, resetSettings, updateSettings, useSettings } from "@/lib/settings";
import type { Currency } from "@/lib/types";

export function SettingsPage() {
  useTitle("Settings");
  const settings = useSettings();
  const live = useLive();
  const health = useSystemHealth();
  const gateway = health.data?.gateway;

  return (
    <>
      <PageHeader
        icon={<SettingsIcon className="size-5" />}
        title="Settings"
        description="Preferences for this browser. They are kept in local storage and never sent to the server."
        actions={
          <Button icon={RotateCcw} onClick={resetSettings}>
            Reset to defaults
          </Button>
        }
      />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <Card title="Updates" subtitle="How pages stay current">
          <div className="space-y-5">
            <Switch
              id="live-updates"
              label="Live updates"
              description="Keep a WebSocket to the gateway's event feed open; pages refresh the moment an event says their data changed."
              checked={settings.liveUpdates}
              onChange={(liveUpdates) => updateSettings({ liveUpdates })}
            />
            <Field
              label="Fallback refresh"
              hint={
                settings.liveUpdates
                  ? `With live updates on, pages also re-poll every ${settings.refreshSeconds * 4} s as a safety net.`
                  : `With live updates off, pages poll every ${settings.refreshSeconds} s.`
              }
            >
              <div>
                <Segmented
                  label="Fallback refresh interval"
                  value={settings.refreshSeconds}
                  onChange={(refreshSeconds) => updateSettings({ refreshSeconds })}
                  options={[10, 30, 60].map((s) => ({ value: s, label: `${s} s` }))}
                />
              </div>
            </Field>
          </div>
        </Card>
        <Card title="Display" subtitle="Defaults for money and charts">
          <Field
            label="Default currency"
            htmlFor="default-currency"
            hint="Used for headline balances, volume and charts. Amounts in tables always show their own currency."
          >
            <Select
              id="default-currency"
              value={settings.defaultCurrency}
              onChange={(e) => updateSettings({ defaultCurrency: e.target.value as Currency })}
              className="w-40"
            >
              {CURRENCIES.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </Select>
          </Field>
        </Card>
        <Card title="Connection" subtitle="Where this dashboard gets its data">
          <DescriptionList
            items={[
              { label: "API gateway", value: <span className="font-mono text-[12px]">{window.location.origin}/v1</span> },
              { label: "Live feed", value: <span className="font-mono text-[12px]">/v1/events/live (WebSocket)</span> },
              { label: "Feed status", value: `${live.status}${live.connectedSince ? `, connected ${formatRelative(new Date(live.connectedSince).toISOString())}` : ""}` },
              { label: "Last message", value: live.lastMessageAt ? formatDateTime(new Date(live.lastMessageAt).toISOString()) : "—" },
              { label: "Gateway", value: gateway ? `${gateway.service} ${gateway.version} · ${gateway.environment}` : "—" },
              { label: "Platform", value: health.data ? statusSpec(health.data.status).label : "—" },
            ]}
          />
        </Card>
        <Card title="About" subtitle="Distributed Financial Transaction Processing System">
          <div className="space-y-2 text-[13px] text-ink-2">
            <p>
              A React + TypeScript operations console over seven FastAPI services, PostgreSQL and Redis Streams. Every
              number on screen comes from the API gateway; nothing is mocked.
            </p>
            <p className="text-xs text-ink-3">
              Private: DFTPS has one account, its owner, signed in with a password and an authenticator code. It
              listens on this computer only (127.0.0.1). Defaults: live updates {DEFAULT_SETTINGS.liveUpdates ? "on" : "off"},{" "}
              {DEFAULT_SETTINGS.defaultCurrency}, {DEFAULT_SETTINGS.refreshSeconds} s fallback.
            </p>
          </div>
        </Card>
      </div>
    </>
  );
}
