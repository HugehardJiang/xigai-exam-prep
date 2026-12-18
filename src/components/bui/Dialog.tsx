import { X } from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import { type ReactNode, useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { useFocusTrap } from '../../hooks/useFocusTrap';
import { EASE_OUT } from '../../lib/motion';
import { cn } from '../../lib/utils';

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title?: ReactNode;
  description?: ReactNode;
  headerExtra?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
  size?: 'sm' | 'md' | 'lg' | 'xl';
  className?: string;
  showCloseButton?: boolean;
  align?: 'center' | 'top';
  closeOnBackdropClick?: boolean;
}

const SIZE_CLASS: Record<NonNullable<DialogProps['size']>, string> = {
  sm: 'max-w-md',
  md: 'max-w-lg',
  lg: 'max-w-2xl',
  xl: 'max-w-3xl',
};

export function Dialog({
  open,
  onClose,
  title,
  description,
  headerExtra,
  footer,
  children,
  size = 'lg',
  className,
  showCloseButton = true,
  align = 'center',
  closeOnBackdropClick = true,
}: DialogProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const descId = useId();

  useFocusTrap(open, panelRef, onClose);

  const content = (
    <AnimatePresence>
      {open && (
        <motion.div
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          initial={{ opacity: 0 }}
          transition={{ duration: 0.16, ease: EASE_OUT }}
          className={cn(
            'fixed inset-0 z-50 flex justify-center bg-black/50 px-4 backdrop-blur-[2px]',
            align === 'top' ? 'items-start pt-12 pb-6 sm:pt-16' : 'items-center py-6',
          )}
          onClick={closeOnBackdropClick ? onClose : undefined}
        >
          <motion.div
            ref={panelRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby={title ? titleId : undefined}
            aria-describedby={description ? descId : undefined}
            tabIndex={-1}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: 8, scale: 0.985 }}
            initial={{ opacity: 0, y: 8, scale: 0.985 }}
            transition={{ duration: 0.22, ease: EASE_OUT }}
            onClick={(e) => e.stopPropagation()}
            className={cn(
              'flex max-h-[86vh] w-full flex-col overflow-hidden rounded-2xl border border-zinc-200 bg-white text-zinc-950 shadow-2xl outline-none dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-50',
              SIZE_CLASS[size],
              className,
            )}
          >
            {(title || headerExtra || showCloseButton) && (
              <div className="flex shrink-0 items-start justify-between gap-3 border-b border-zinc-200 px-5 py-4 dark:border-zinc-800">
                <div className="min-w-0 flex-1">
                  {title && (
                    <h2
                      id={titleId}
                      className="text-base font-semibold tracking-tight text-zinc-950 dark:text-zinc-50"
                    >
                      {title}
                    </h2>
                  )}
                  {description && (
                    <p id={descId} className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                      {description}
                    </p>
                  )}
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  {headerExtra}
                  {showCloseButton && (
                    <button
                      type="button"
                      onClick={onClose}
                      aria-label="关闭弹窗"
                      className="flex size-8 items-center justify-center rounded-full text-zinc-500 transition-colors duration-150 ease-out hover:bg-zinc-100 hover:text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-zinc-400 dark:text-zinc-400 dark:hover:bg-zinc-900 dark:hover:text-zinc-50"
                    >
                      <X aria-hidden="true" className="size-4" />
                    </button>
                  )}
                </div>
              </div>
            )}

            <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>

            {footer && (
              <div className="shrink-0 border-t border-zinc-200 px-5 py-3.5 dark:border-zinc-800">
                {footer}
              </div>
            )}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );

  if (typeof document === 'undefined') return null;
  return createPortal(content, document.body);
}
