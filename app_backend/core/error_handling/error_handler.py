"""
Error Handler for Story Editor
Provides centralized error handling and logging
"""

import logging
import traceback
from typing import Optional, Callable
from PyQt5.QtWidgets import QMessageBox, QWidget
from PyQt5.QtCore import QObject, pyqtSignal


class ErrorHandler(QObject):
    """Centralized error handler for the application"""
    
    # Signals
    error_occurred = pyqtSignal(str, str)  # error_type, error_message
    warning_occurred = pyqtSignal(str, str)  # warning_type, warning_message
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_logging()
        self._error_callbacks = {}
        self._warning_callbacks = {}
    
    def _setup_logging(self):
        """Setup logging configuration"""
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler('mkstudio.log'),
                logging.StreamHandler()
            ]
        )
        self.logger = logging.getLogger('MKStudio')
    
    def handle_error(self, error: Exception, context: str = "", 
                    show_dialog: bool = True, parent_widget: Optional[QWidget] = None) -> bool:
        """
        Handle an error with logging and optional user notification
        
        Args:
            error: The exception that occurred
            context: Context where the error occurred
            show_dialog: Whether to show error dialog to user
            parent_widget: Parent widget for dialog
            
        Returns:
            bool: True if error was handled successfully
        """
        error_type = type(error).__name__
        error_message = str(error)
        
        # Log the error
        self.logger.error(f"Error in {context}: {error_type} - {error_message}")
        self.logger.error(f"Traceback: {traceback.format_exc()}")
        
        # Emit signal
        self.error_occurred.emit(error_type, error_message)
        
        # Call custom callback if registered
        if error_type in self._error_callbacks:
            try:
                self._error_callbacks[error_type](error, context)
            except Exception as callback_error:
                self.logger.error(f"Error in error callback: {callback_error}")
        
        # Show dialog if requested
        if show_dialog:
            self._show_error_dialog(error_type, error_message, context, parent_widget)
        
        return True
    
    def handle_warning(self, warning_message: str, context: str = "",
                      show_dialog: bool = False, parent_widget: Optional[QWidget] = None) -> bool:
        """
        Handle a warning with logging and optional user notification
        
        Args:
            warning_message: The warning message
            context: Context where the warning occurred
            show_dialog: Whether to show warning dialog to user
            parent_widget: Parent widget for dialog
            
        Returns:
            bool: True if warning was handled successfully
        """
        # Log the warning
        self.logger.warning(f"Warning in {context}: {warning_message}")
        
        # Emit signal
        self.warning_occurred.emit("Warning", warning_message)
        
        # Call custom callback if registered
        if "Warning" in self._warning_callbacks:
            try:
                self._warning_callbacks["Warning"](warning_message, context)
            except Exception as callback_error:
                self.logger.error(f"Error in warning callback: {callback_error}")
        
        # Show dialog if requested
        if show_dialog:
            self._show_warning_dialog(warning_message, context, parent_widget)
        
        return True
    
    def _show_error_dialog(self, error_type: str, error_message: str, 
                          context: str, parent_widget: Optional[QWidget]):
        """Show error dialog to user"""
        try:
            title = f"Lỗi {error_type}"
            if context:
                title += f" - {context}"
            
            message = f"Đã xảy ra lỗi:\n\n{error_message}"
            if context:
                message += f"\n\nVị trí: {context}"
            
            QMessageBox.critical(parent_widget or None, title, message)
        except Exception as e:
            self.logger.error(f"Failed to show error dialog: {e}")
    
    def _show_warning_dialog(self, warning_message: str, context: str,
                            parent_widget: Optional[QWidget]):
        """Show warning dialog to user"""
        try:
            title = "Cảnh báo"
            if context:
                title += f" - {context}"
            
            message = f"Cảnh báo:\n\n{warning_message}"
            if context:
                message += f"\n\nVị trí: {context}"
            
            QMessageBox.warning(parent_widget or None, title, message)
        except Exception as e:
            self.logger.error(f"Failed to show warning dialog: {e}")
    
    def register_error_callback(self, error_type: str, callback: Callable):
        """Register a custom callback for specific error type"""
        self._error_callbacks[error_type] = callback
    
    def register_warning_callback(self, warning_type: str, callback: Callable):
        """Register a custom callback for specific warning type"""
        self._warning_callbacks[warning_type] = callback
    
    def safe_execute(self, func: Callable, *args, context: str = "", 
                    show_dialog: bool = True, parent_widget: Optional[QWidget] = None, **kwargs):
        """
        Safely execute a function with error handling
        
        Args:
            func: Function to execute
            *args: Function arguments
            context: Context for error reporting
            show_dialog: Whether to show error dialog
            parent_widget: Parent widget for dialog
            **kwargs: Function keyword arguments
            
        Returns:
            Tuple[bool, Any]: (success, result)
        """
        try:
            result = func(*args, **kwargs)
            return True, result
        except Exception as e:
            self.handle_error(e, context, show_dialog, parent_widget)
            return False, None
    
    def log_info(self, message: str, context: str = ""):
        """Log info message"""
        if context:
            self.logger.info(f"{context}: {message}")
        else:
            self.logger.info(message)
    
    def log_debug(self, message: str, context: str = ""):
        """Log debug message"""
        if context:
            self.logger.debug(f"{context}: {message}")
        else:
            self.logger.debug(message)


# Global error handler instance
_error_handler = None

def get_error_handler() -> ErrorHandler:
    """Get global error handler instance"""
    global _error_handler
    if _error_handler is None:
        _error_handler = ErrorHandler()
    return _error_handler

def handle_error(error: Exception, context: str = "", show_dialog: bool = True, 
                parent_widget: Optional[QWidget] = None) -> bool:
    """Convenience function to handle errors"""
    return get_error_handler().handle_error(error, context, show_dialog, parent_widget)

def handle_warning(warning_message: str, context: str = "", show_dialog: bool = False,
                  parent_widget: Optional[QWidget] = None) -> bool:
    """Convenience function to handle warnings"""
    return get_error_handler().handle_warning(warning_message, context, show_dialog, parent_widget)

def safe_execute(func: Callable, *args, context: str = "", show_dialog: bool = True,
                parent_widget: Optional[QWidget] = None, **kwargs):
    """Convenience function to safely execute functions"""
    return get_error_handler().safe_execute(func, *args, context=context, 
                                          show_dialog=show_dialog, parent_widget=parent_widget, **kwargs)
