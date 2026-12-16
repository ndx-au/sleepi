# Compose services

The native Sleepi daemon runs the lifecycle and probe commands in its JSON
configuration. Set these commands up for the whole Compose group and test
them against a disposable copy. Leave shared dependencies outside the group.

If an existing service invokes the reference Python Docker Compose helper,
keep its original interpreter and files available until that service's
commands are migrated. Read the
[Compose operations guide](https://github.com/ndx-au/sleepi/blob/main/share/user-kit/COMPOSE.md)
for its group ownership and shutdown constraints.
