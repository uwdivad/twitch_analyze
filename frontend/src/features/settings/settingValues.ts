import type { SettingField, SettingValue } from '../../types';

// Pure helpers for server setting values. A drafted number is kept as the string the
// user typed until it is saved.

function isNumeric(field: SettingField): boolean {
  return field.kind === 'int' || field.kind === 'float';
}

export function formatSettingValue(value: SettingValue): string {
  if (value === null || value === '') {
    return 'empty';
  }
  if (typeof value === 'boolean') {
    return value ? 'on' : 'off';
  }
  return String(value);
}

// Returns a message when a drafted value can't be saved; the backend validates again.
export function validateSetting(field: SettingField, value: SettingValue): string {
  if (value === null || !isNumeric(field)) {
    return '';
  }
  const text = String(value).trim();
  const number = Number(text);
  if (text === '' || !Number.isFinite(number)) {
    return 'Enter a number';
  }
  if (field.kind === 'int' && !Number.isInteger(number)) {
    return 'Enter a whole number';
  }
  if (field.minimum !== null && number < field.minimum) {
    return `Minimum ${field.minimum}`;
  }
  if (field.maximum !== null && number > field.maximum) {
    return `Maximum ${field.maximum}`;
  }
  return '';
}

// Numbers are edited as strings; send them as numbers once they validate.
export function toPayloadValue(field: SettingField | undefined, value: SettingValue): SettingValue {
  if (value === null || !field || !isNumeric(field)) {
    return value;
  }
  const number = Number(String(value).trim());
  return Number.isFinite(number) ? number : value;
}

// True when a drafted value is what the field already has, so there is nothing to save.
// A null draft ("clear the override") always counts as a change.
export function isUnchanged(field: SettingField, value: SettingValue): boolean {
  if (value === null) {
    return false;
  }
  // A secret's saved value is never sent to the browser; only "typed nothing over nothing" is unchanged.
  return field.secret ? value === '' && !field.is_set : String(value) === String(field.value ?? '');
}

// `filter` is already trimmed and lower-cased; empty matches everything.
export function matchesFilter(field: SettingField, filter: string): boolean {
  if (!filter) {
    return true;
  }
  const haystack = `${field.label} ${field.key} ${field.env_var} ${field.description}`.toLowerCase();
  return haystack.includes(filter);
}
