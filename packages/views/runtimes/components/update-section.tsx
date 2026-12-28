import { useT } from "../../i18n";

interface UpdateSectionProps {
  runtimeId: string | null;
  currentVersion: string | null;
  isOnline: boolean;
  launchedBy?: string | null;
}

export function UpdateSection({ currentVersion, launchedBy }: UpdateSectionProps) {
  const { t } = useT("runtimes");
  return (
    <div className="flex items-center gap-2 flex-wrap">
      <span className="text-caption text-muted-foreground">{t(($) => $.update.cli_version_label)}</span>
      <span className="text-caption font-mono">{currentVersion ?? t(($) => $.update.version_unknown)}</span>
      {launchedBy === "desktop" && (
        <span className="text-caption text-muted-foreground">{t(($) => $.update.managed_by_desktop)}</span>
      )}
    </div>
  );
}
