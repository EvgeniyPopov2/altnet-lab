// src/screens/SiteBuilder/palette/Palette.tsx
import React from "react";
import type { InsertChoice } from "../../../builder/SortableCanvas";
import IconSvg from "./IconSvg";
import { groupsWithItems, widgetTitle } from "./blocksMeta";
import { WIDGET_DRAG_TYPE } from "./drag";

type Props = { onInsert: (type: InsertChoice) => void; query?: string };

function Group({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="studio-group">
      <div className="px-1 pb-2 text-xs uppercase tracking-wide text-[#9aa3b2]">{title}</div>
      <div className="flex flex-wrap gap-2">{children}</div>
    </div>
  );
}

function Item({
  label,
  icon,
  disabled,
  onClick,
  hint,
  dragType,
}: {
  label: string;
  icon: string;
  disabled?: boolean;
  onClick?: () => void;
  hint?: string;
  dragType?: InsertChoice;
}) {
  return (
    <button
      className={`px-2 py-1 rounded-lg text-sm border ${disabled ? "cursor-not-allowed opacity-50 border-[#1f2751] bg-[#0b1022]" : "bg-[#101735] hover:bg-[#121b3f] border-[#1f2751]"} text-[#e6e9f4] inline-flex items-center gap-2`}
      onClick={disabled ? undefined : onClick}
      title={hint}
      aria-disabled={disabled}
      disabled={disabled}
      data-widget={dragType}
      draggable={Boolean(dragType)}
      onDragEnd={event=>event.currentTarget.removeAttribute("data-dragging")}
      onDragStart={dragType ? (event) => {
        event.currentTarget.dataset.dragging="true";
        event.dataTransfer.effectAllowed = "copy";
        event.dataTransfer.setData(WIDGET_DRAG_TYPE, dragType);
      } : undefined}
    >
      <IconSvg name={icon} />
      <span>{label}</span>
    </button>
  );
}

/** Палитра блоков: рендерится из метаданных. */
export default function Palette({ onInsert, query = "" }: Props) {
  const groups = React.useMemo(() => groupsWithItems(query), [query]);
  return (
    <div className="grid gap-2">
      {groups.length === 0 && <p className="text-sm text-[#9aa3b2]" role="status">Виджеты не найдены.</p>}
      {groups.map(({ group, items }) => (
        <Group key={group} title={group}>
          {items.map((m, index) =>
            m.type === "unsupported" ? (
              <Item
                key={`${m.id}-${index}`}
                label={widgetTitle(m)}
                icon={m.icon}
                disabled
                hint="Скоро"
              />
            ) : (
              <Item
                key={`${m.id}-${index}`}
                label={widgetTitle(m)}
                icon={m.icon}
                onClick={() => onInsert(m.type)}
                dragType={m.type}
                hint={m.description}
              />
            )
          )}
        </Group>
      ))}
    </div>
  );
}
