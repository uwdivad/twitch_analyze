import React from 'react';

import type { PlatformMeta } from './platforms';

type HandleEditorProps = {
  meta: PlatformMeta;
  current: string;
  isOverridden: boolean;
  // An empty handle removes the override.
  onApply: (handle: string) => void;
  onClose: () => void;
};

// Inline form for giving one platform its own handle. Escape and Cancel close it
// without applying.
export function HandleEditor({ meta, current, isOverridden, onApply, onClose }: HandleEditorProps) {
  const [value, setValue] = React.useState(current);
  const inputId = React.useId();

  const applyAndClose = (handle: string) => {
    onApply(handle);
    onClose();
  };

  const handleSubmit = (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    applyAndClose(value.trim());
  };

  return (
    <form className="streams-handle-editor" onSubmit={handleSubmit}>
      <label className="streams-visually-hidden" htmlFor={inputId}>
        {meta.label} handle
      </label>
      <input
        id={inputId}
        className="field streams-handle-input"
        type="text"
        autoComplete="off"
        spellCheck={false}
        autoFocus
        placeholder={`${meta.handlePrefix}…`}
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            onClose();
          }
        }}
      />
      <button type="submit" className="btn btn-sm btn-primary">
        Apply
      </button>
      {isOverridden ? (
        <button type="button" className="btn btn-sm btn-ghost" onClick={() => applyAndClose('')}>
          Use main name
        </button>
      ) : null}
      <button type="button" className="btn btn-sm btn-ghost" onClick={onClose}>
        Cancel
      </button>
    </form>
  );
}
