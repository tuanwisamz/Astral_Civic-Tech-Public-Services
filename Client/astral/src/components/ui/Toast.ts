import { createContext, useContext } from 'react'

// The toast hook; the provider that renders the toast is ToastProvider.tsx.
export interface ToastAction {
  label: string
  onClick: () => void
}

export type ShowToast = (message: string, action?: ToastAction, ms?: number) => void

export const ToastContext = createContext<ShowToast>(() => {})

export const useToast = () => useContext(ToastContext)
