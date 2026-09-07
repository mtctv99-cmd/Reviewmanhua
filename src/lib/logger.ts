import { invoke } from "@tauri-apps/api/core";

/**
 * Structured logging module for MK Studio frontend.
 *
 * Provides consistent logging format across all frontend components.
 */

type LogLevel = 'debug' | 'info' | 'warn' | 'error';

interface LogContext {
  [key: string]: any;
}

class Logger {
  private context: string;
  private enabled: boolean;

  constructor(context: string) {
    this.context = context;
    // Enable logging in development, can be controlled via env
    this.enabled = import.meta.env.DEV || import.meta.env.VITE_ENABLE_LOGGING === 'true';
  }

  private log(level: LogLevel, message: string, context?: LogContext) {
    if (!this.enabled && level !== 'error') {
      return; // Only log errors in production by default
    }

    const timestamp = new Date().toISOString();
    const prefix = `[${timestamp}] [${level.toUpperCase()}] [${this.context}]`;
    const contextStr = context ? ` ${JSON.stringify(context)}` : '';
    const fullMessage = `${this.context}: ${message}${contextStr}`;

    switch (level) {
      case 'debug':
        console.debug(prefix, message, contextStr);
        break;
      case 'info':
        console.info(prefix, message, contextStr);
        break;
      case 'warn':
        console.warn(prefix, message, contextStr);
        break;
      case 'error':
        console.error(prefix, message, contextStr);
        break;
    }

    if (typeof window !== "undefined" && (window as any).__TAURI_INTERNALS__) {
      invoke("log_from_frontend", { level, message: fullMessage }).catch(() => {});
    }
  }

  /**
   * Log debug message (only in development)
   */
  debug(message: string, context?: LogContext) {
    this.log('debug', message, context);
  }

  /**
   * Log info message
   */
  info(message: string, context?: LogContext) {
    this.log('info', message, context);
  }

  /**
   * Log warning message
   */
  warn(message: string, context?: LogContext) {
    this.log('warn', message, context);
  }

  /**
   * Log error message (always logged, even in production)
   */
  error(message: string, error?: Error | unknown, context?: LogContext) {
    const errorContext = {
      ...context,
      error: error instanceof Error ? {
        name: error.name,
        message: error.message,
        stack: error.stack,
      } : error,
    };
    this.log('error', message, errorContext);
  }
}

/**
 * Create a logger instance for a specific context.
 *
 * @param context - Context name (usually component or module name)
 * @returns Logger instance
 *
 * @example
 * ```typescript
 * import { createLogger } from '@/lib/logger';
 *
 * const logger = createLogger('EditorWorkspace');
 *
 * logger.info('Loading project', { projectId: '123' });
 * logger.error('Failed to load project', error, { projectId: '123' });
 * ```
 */
export function createLogger(context: string): Logger {
  return new Logger(context);
}

/**
 * Global logger for general use
 */
export const logger = createLogger('App');
