CHAT_INPUT_SELECTORS = [
    'xpath=//*[@id="m365-chat-input-shared-wrapper"]//div[@contenteditable="true"]',
    'xpath=//*[@id="m365-chat-editor-target-element"]',
    'xpath=//div[@role="textbox" and @contenteditable="true"]',
    'xpath=//div[@contenteditable="true" and contains(@class, "input")]',
    'textarea[placeholder*="Ask"]',
    'textarea[placeholder*="Type"]',
    'textarea[role="textbox"]',
    'div[role="textbox"]',
    'div[contenteditable="true"]',
]

NEW_CHAT_SELECTORS = [
    'xpath=//*[@id="new-chat-div"]',
    'xpath=//*[@id="new-chat-button"]',
    'button[aria-label="New chat"]',
    'button[aria-label="Start new chat"]',
    'button:has-text("New chat")',
    'button:has-text("New conversation")',
    '[class*="new-chat"]',
]

BOT_RESPONSE_SELECTORS = [
    'article[role="article"]',
    'div[role="article"]',
    '[data-testid="chat-message"]',
    '[data-testid="bot-message"]',
    '[data-testid="assistant-message"]',
    '[data-role="bot-message"]',
    '[data-role="assistant"]',
    '[class*="bot-message"]',
    '[class*="assistant-message"]',
    '[class*="response-message"]',
    '[class*="messageContent"]',
    '[class*="chatMessage"]',
    ".ac-textBlock",
    '[class*="ac-text"]',
    '[class*="response-text"]',
]

COPILOT_URLS = [
    "https://m365.cloud.microsoft/chat/?auth=2&origindomain=Office",
    "https://copilot.microsoft.com/",
    "https://www.bing.com/chat",
    "https://m365.cloud.microsoft/chat",
]

LOGIN_EMAIL_SELECTORS = [
    'input[type="email"]',
    'input[name="loginfmt"]',
    "input#i0116",
]
LOGIN_PASSWORD_SELECTORS = [
    'input[type="password"]',
    'input[name="passwd"]',
    "input#i0118",
]
LOGIN_NEXT_SELECTORS = [
    'input[type="submit"]',
    'button[type="submit"]',
    "input#idSIButton9",
    'button:has-text("Next")',
    'button:has-text("Sign in")',
    'button:has-text("Yes")',
]
LOGIN_URL_MARKERS = ["login", "signin", "auth", "oauth", "aad", "microsoftonline"]
LOGIN_MFA_MARKERS = [
    "approve sign in",
    "enter code",
    "two-step",
    "verification",
    "authenticator",
    "mfa",
]
GENERATION_MARKERS = [
    "stop responding",
    "stop generating",
    "cancel generating",
    "generating response",
    "working on it",
    "lining things up",
    "adding final touches",
]
