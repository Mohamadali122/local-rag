# Engineering onboarding handbook

## First week
Your first week is about access, context and one small change shipped to production. Your manager assigns you an
onboarding buddy from another team so that you hear about the organisation from more than one angle. On day one you
receive your laptop, your badge and an invitation to the engineering chat. On day two you pair with your buddy on a
real ticket. By the end of the week you should have opened at least one pull request, read the architecture overview
and attended the weekly engineering demo. Nobody expects you to understand every system in your first month; the
goal is to know where to look and whom to ask. Keep a running list of questions and bring it to your weekly one-to-one.
If something in this handbook is outdated, fix it: the handbook lives in the same repository as the internal tools.

## Accounts and devices
Laptops are delivered pre-configured by the endpoint team. Before connecting to any internal system you must enable
full-disk encryption with BitLocker and keep it enabled; the device compliance check blocks network access otherwise.
Install updates within seven days of release. Personal devices may be used for chat and email only, never for source
code. Remote access to the internal network uses the company VPN; request it by opening a ticket of type ACCESS-REQ
in the service desk, which your manager approves. Production access is separate and requires completed security
training plus a second approval from the service owner. Hardware security keys are issued for administrator
accounts and must be registered within your first week.

## Ways of working
We review every change. Small pull requests are reviewed within one working day. We write a short design note before
any change that touches more than one service, and we record decisions in the architecture decision log.
