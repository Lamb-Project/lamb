# Cost limits in USD

**Administration > Cost Management** says when LAMB does not know the price of a model. Until now those calls counted as free, so a limit in USD never stopped the assistant.

- The administrator of the installation enters the price of the model, in USD per million tokens, in the same dialog as the limit. It applies to every organization, from that moment. A price of 0 is a free model.
- LAMB refuses a new limit for an assistant whose model has no price.
- An earlier limit on such an assistant stays, and the list marks it **Not applied: no price**. The assistant keeps answering. Review this list after the upgrade.
- A limit is a positive amount, or blank for no limit. LAMB used to accept 0 and then save no limit.
- The list, the limit and the check before each call read the same total. Each call keeps the cost it had, so changing a price does not change what was spent.
