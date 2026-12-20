const BADGES: Record<string, { label: string; className: string }> = {
  azure: { label: 'Azure', className: 'badge badge-azure' },
  jira: { label: 'Jira', className: 'badge badge-jira' },
  confluence: { label: 'Confluence', className: 'badge badge-confluence' },
  servicenow: { label: 'ServiceNow', className: 'badge badge-snow' },
};

export function badgeFor(source: string) {
  return BADGES[source] ?? { label: source, className: 'badge' };
}
