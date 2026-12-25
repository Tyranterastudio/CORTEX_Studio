import { Check } from "lucide-react";
import { createContext, use, useCallback, useRef, useState, type ReactNode } from "react";

const ToastContext = createContext<(message: string) => void>(() => undefined);

export const useToast = () => use(ToastContext);

/** Confirms a completed action. Failures are shown where they happened, never here. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toast, setToast] = useState<{ id: number; message: string } | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const show = useCallback((message: string) => {
    clearTimeout(timer.current);
    setToast({ id: Date.now(), message });
    timer.current = setTimeout(() => setToast(null), 4_000);
  }, []);
  return (
    <ToastContext value={show}>
      {children}
      <div className="toast-region" role="status">
        {toast && (
          <div key={toast.id} className="toast">
            <Check size={16} aria-hidden /> {toast.message}
          </div>
        )}
      </div>
    </ToastContext>
  );
}
