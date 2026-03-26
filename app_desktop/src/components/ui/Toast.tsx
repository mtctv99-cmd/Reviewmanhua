import toast, { Toaster as HotToaster } from 'react-hot-toast';
import './Toast.css';

export function Toaster() {
  return (
    <HotToaster
      position="bottom-right"
      toastOptions={{
        duration: 4000,
        style: {
          background: 'var(--bg-elevated)',
          color: 'var(--text-primary)',
          border: '1px solid var(--border-default)',
          borderRadius: 'var(--radius-md)',
          padding: '14px 18px',
          boxShadow: 'var(--shadow-lg)',
          minWidth: '300px',
          maxWidth: '420px',
        },
        success: {
          iconTheme: {
            primary: 'var(--success)',
            secondary: 'var(--bg-elevated)',
          },
          style: {
            borderLeft: '3px solid var(--success)',
          },
        },
        error: {
          iconTheme: {
            primary: 'var(--error)',
            secondary: 'var(--bg-elevated)',
          },
          style: {
            borderLeft: '3px solid var(--error)',
          },
        },
        loading: {
          iconTheme: {
            primary: 'var(--accent-primary)',
            secondary: 'var(--bg-elevated)',
          },
        },
      }}
    />
  );
}

// Helper functions
export const showToast = {
  success: (message: string) => toast.success(message),
  error: (message: string) => toast.error(message),
  loading: (message: string) => toast.loading(message),
  promise: <T,>(
    promise: Promise<T>,
    messages: {
      loading: string;
      success: string;
      error: string;
    }
  ) => toast.promise(promise, messages),
  custom: (message: string) => toast(message),
  dismiss: (toastId?: string) => toast.dismiss(toastId),
};
