### Chat-only accounts retired

Students enter chat through an LTI launch. Chat-only accounts can no longer sign in, including on installations that enabled `LAMB_ALLOW_END_USER_PASSWORD_SIGNIN`. Existing direct sessions expire and API keys owned by these accounts stop working. Retired accounts, their earlier conversations and teachers' existing history access remain in place.

Removed the sign-in switch, chat-only account creation and filtering, the `lamb user create --user-type` option, the separate dashboard count and the organization administrator's direct assistant grant endpoints. Old grants no longer authorize chat. Creator accounts, assistant sharing and LTI publications continue to work. A retired account keeps the shares it already had but cannot receive new ones, and the dashboards do not count it as active.
