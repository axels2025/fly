---
type: docs
---
# Changelog

## 2026-12-26 · Change anything about a trip, and an app for the whole family

**Trip settings**
- Everything about the main trip can now be changed on the **Trip settings** page: travel class (economy, premium economy, business, first), adults and children, home airport, departure airports, destinations, dates, length of stay, number of stops, waiting times, stopover cities and lengths, longest journey, airlines to avoid, and all price limits. City names work as well as airport codes.
- **Prices are kept per class.** A class used for the first time starts with rough targets, so check them. Switching back brings back your own targets and the results found so far.
- Class and travellers can't be changed while a search is running. fly says so, and you try again a few minutes later.
- Points sales and sale pages are only followed closely for business class.

**Family**
- Everyone has their own sign-in: first name and own passcode. The person who runs fly adds people on the **Family** page and sends each a link that works once, for 7 days. Nobody can sign up without one.
- The shared household passcode now belongs to the person who runs fly and opens no other account.
- Everyone can add up to 6 trips with the same choices as the main trip. These trips now get the same search as the main one: real fares with flights, seller and total price, **When to fly**, **Check now**, **Save** and **Hide**.
- People see only their own trips and those shared with them, and shared trips can't be changed. People who run fly see everything. The main trip can be shared too, with its fare alerts.
- Family trips and the main trip take turns, and so do people. All trips share one search allowance, so while family trips are active, the main trip gets about half as many searches as before. Each family member can ask for 3 live looks a day.

## 2026-12-26 · Business only counts with proof, and honest points prices

- **Business class needs evidence for every long flight:** the cabin Google Flights states, or the booking letters in the seller's link. Everything else is marked "business not confirmed" in the app, on Telegram and in the notes. Oman Air sells cheaper fares with economy between Australia and Asia, so a search for business is not proof.
- Fares known to include economy on a long flight are dropped. When two sellers ask nearly the same price, fly picks the one that shows the cabins.
- **Alerts:** a confirmed fare under the target comes first (🟢). An unconfirmed one is still sent, but as 🟡 with "business not confirmed". You get a new message if it is confirmed later.
- **Points trips** whose last seen flights break your stop rules are left out until a new look shows better ones.
- Points trips now show today's price and the price in a typical sale (the middle of the last two years' sales), and say when taxes are a guess or the flights haven't been checked.

## 2026-12-26 · Final polish: home city first, alerts you can decide on, safer sign-in

- **Other Australian cities.** When a date pair turns out cheap, fly now tries it from Melbourne first, then Sydney, Brisbane and Adelaide. The top of the app also says what leaving from Melbourne itself costs.
- **Under-target alerts** now include the price for two, the dates, the seller and what to check. If a fare fly alerted you about is no longer sold or climbs back above the target, you get one follow-up. Fares under the target are rechecked daily.
- **Trips** shows the main drawbacks on each card, such as a 50-minute change or long flights on 737-size jets. You can sort by travel time, or show only trips with wide-body jets on long flights.
- **Your own flights:** each trip from another city links to flights between Melbourne and that city on the right days.
- **Status** says roughly how long the search allowance lasts.
- **Pages that refuse automated visits** or no longer exist rest for two weeks after three failed tries, so other pages get checked sooner.
- **If fly stops searching** for 9 hours, the Telegram bot tells you once, and again when it is back.
- **Sign-in:** eight wrong passcodes pause that device for five minutes. There is a sign-out link.

## 2026-12-26 · New app, smarter fare search, save and hide trips

**The app**
- **Trips** opens with the best real fare and how far it is from your target. Each trip shows its flights and stops to scale, the seller, the price for two and what to check before paying.
- **When to fly** shows the cheapest known return for every departure day from each Australian city. Pick a day to see its trips.
- **Check now** looks one trip up with the sellers while you wait. **Save** has fly check a trip daily and message you when it gets 3% cheaper or is no longer sold. **Hide** removes a trip from the app and from all messages.
- Points and technical details moved to their own tabs. The page always shows the latest saved data.
- The old price chart is gone: it mostly showed which routes had been searched that day.

**The search**
- fly now looks around its best finds: other return dates with the same flight out, nearby departure days, and Frankfurt, Amsterdam and Paris on the same dates. Every other lookup goes there.
- Listed prices are corrected by how each route usually turns out. On average the real price has been about 19% higher.
- Connections under 60 minutes are flagged.

**Telegram** (admins): `/trips` lists the best fares, `/check 1` looks one up now, `/save 1` follows it.

Checks you ask for have their own allowance of 12 requests a day (2 to 4 per check), from the same one-off total of 950.

## 2026-12-23 · Flights within Australia no longer counted

- Prices and the A$5,000 / A$2,500 targets no longer include a flight between Melbourne and another departure airport. You look for those yourself. A trip from elsewhere says "plus your own flights Melbourne–Perth", for example.
- Getting from a far European airport (e.g. Madrid, Istanbul) to Germany, the Netherlands or Paris is still included. Its numbers are in `europe_airports` in [[Decision Rules]].

## 2026-12-23 · One ticket per direction, new stop rules, date scans, only fares with a seller

**Your trip rules**
- **No more separate Australia–Asia and Asia–Europe trips**, in cash, points or a mix. fly no longer searches, combines or alerts on them.
- **Stops:** up to 6 hours, or 24–48 hours in Bangkok, Singapore, Hanoi or the Middle East. Everything else is invalid. [[Cash Fares Latest]] counts what was left out and why. Edit `stops` in [[Decision Rules]].

**What works differently**
1. **Date scans (Ignav).** fly checks every departure date in the trip windows, for all stays of 150–180 days, to 24 European airports from five Australian cities. It then opens the cheapest dates to see the real flights. It uses at most 28 requests a day and stops at 950 in total, below the free limit of 1,000.
2. **A seller is required.** Some cheap listed prices turned out to have no seller. A fare now counts only when a named airline or agency sells that exact trip as one booking.
3. **Best real fares are kept** in [[Trip comparison]], the dashboard, and the daily and weekly messages, and rechecked every few days. The daily message mentions the best one when it is A$6,500 pp or less and has dropped by at least 3%.
4. **Points trips can alert**, marked "check first", because balances and account prices aren't confirmed.
5. **Points prices:** offers an Australian member can't use are ignored, and so are hotel-points sales filed under airlines. Unknown taxes use the program's typical tax instead of A$600.
6. **Award search runs month by month**, so October and November flights home are no longer cut off.
7. **Research isn't repeated:** at most 8 lookups a day and 3 a week per program, and none already asked in the last 14 days.
8. **Adverts are read more strictly** (city, currency, expiry, maximum stay). They only choose which route to scan next.
9. **Points sales** alert when they bring a specific trip near the target, and show the price per 1,000 points that trip needs.

## 2026-12-23 · Advertised prices removed, no repeated daily message

- **Advertised prices are gone** from the daily and weekly messages, [[Trip comparison]], [[Cash Fares Latest]] and the dashboard. They come without dates and usually can't be booked. An advert now only makes fly search that route on Google Flights with real dates. Only a price found there is shown.
- **The daily message only contains what's new.** Trip-watch lines already sent in the last digest aren't sent again. With nothing new and no trip near the target, no message is sent. The Digest note is still written.
- Search-coverage warnings stay in the notes and no longer trigger a message.

## 2026-12-18 · Dashboard health and search coverage

- Each run checks up to six due pages independently of the planner. Failed pages rotate to the back. The dashboard lists sources needing setup or a manual check separately.
- Pages with HTTP/2 protocol errors get one retry over HTTP/1.1. Daily guides, explainers, fee policies and terms pages move to a weekly schedule.
- Empty fare searches appear separately from errors. A cached empty result no longer counts as another failure. Return sales can try one more stay length within the sale rules and existing search budget.

Newest first. Every change to the agent's behaviour is logged here.
