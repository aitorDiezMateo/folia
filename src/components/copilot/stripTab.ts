/** Shared look of every entry in a Studio strip: presets, saved artifacts, running builds and `+ New`. */
export const stripTab = (active: boolean) =>
  `h-7 shrink-0 whitespace-nowrap rounded-md text-[13px] transition-colors ${
    active ? 'bg-active font-medium text-ink' : 'text-ink-2 hover:bg-hover hover:text-ink'
  }`;
