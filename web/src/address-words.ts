// SPDX-License-Identifier: AGPL-3.0-only
// A field that starts with a value of the page address and follows it when the address changes (back, a link).
import { useState } from "react";

export function useAddressWords(address: string): readonly [string, (value: string) => void] {
  const [field, setField] = useState({ address, value: address });
  if (field.address !== address) setField({ address, value: address });
  return [field.address === address ? field.value : address, (value) => setField({ address, value })];
}
