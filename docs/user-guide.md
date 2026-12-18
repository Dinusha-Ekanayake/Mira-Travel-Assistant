# User guide

This guide is for the two groups who use Mira: travellers on the chat page and Ceylon
Compass staff on the staff page. It describes only what the web app does today.

| Page | Address (local) | Who |
|---|---|---|
| Traveller chat | http://localhost:3100 | Anyone |
| Staff console | http://localhost:3100/staff | Signed-in staff |

## For travellers

### What Mira can help with

Mira helps with holidays in Sri Lanka sold by Ceylon Compass Holidays. It can:

- **Suggest a tour.** Tell Mira what you like, who is travelling and roughly when. It
  asks one question at a time, only for what it still needs. By the third question it
  shows up to three published tours to choose from.
- **Answer questions** about tours, places and policies, using only the company's
  published pages. Each answer shows the sections it is based on under "Sources", and
  questions about a tour's days can show day-by-day cards.
- **Price a published tour** for your group and start date. The price comes from the
  company's rate workbook, never from the chat model.
- **Book** a quoted trip with the booking form (payments are simulated; see
  [Booking](#booking)).
- **Pass a request to a specialist** when a price cannot be given, when you ask for a
  trip that is not in the catalogue, or when you send the team a question.

Mira stays on topic. It declines requests that are not about Sri Lanka holidays,
requests to change prices or its own rules, and attempts to make it ignore its
instructions.

### Getting a price

Mira needs three things to price a tour: the tour, the start date and who is travelling.

- **Who is travelling.** When Mira shows the "Who is travelling?" card, set the number of
  adults with the plus and minus buttons, add each child with their age (0 to 17), pick
  a start date if asked, and press "Get my price". The card allows up to 20 travellers,
  counting children and infants.
- **Dates.** A date that could be read two ways is confirmed with you before any price
  is shown. If you give a day and month without a year, Mira uses the next one and says
  so on the price card ("Please check the year").
- **Children.** Ages decide the rate: under 2 travel as infants, 2 to 11 get child rates,
  and 12 to 17 are charged adult rates.

### The price card

A price card shows:

| Field | Meaning |
|---|---|
| Quote reference | `Q-` followed by letters and digits. Quote it if you contact the team. |
| Tour and dates | The tour name and the start and end dates |
| Travellers | Who the price is for |
| Total price | The whole booking in US dollars |
| Pay now or deposit | Day tours, and trips that start within 30 days, are paid in full. Other trips need a deposit now, with the balance due 30 days before the start. |
| Book this trip | Opens the booking form |

Mira may also suggest up to two related tours after a quote. If you turn on
"Personalise suggestions" (top right of the page), it uses the tours you viewed in this
browser to choose them. It is off by default, and turning it off deletes that history.

### When Mira cannot give a price

Some trips cannot be priced automatically, for example when a rate is missing, out of
date or conflicting, when the group is larger than 20, or when a room arrangement needs
a person to plan it. Mira then shows "A specialist will confirm your price" and opens an
enquiry for the team. It never guesses a price. If Mira needs something from you
instead (for example a start date after today), it asks for it.

### Booking

1. Press "Book this trip" on the price card, or ask Mira to book.
2. Fill in the lead traveller's name, an email address and, if you like, a phone number.
   These go straight to the booking service. They are never sent to the chat, the model
   or the traces.
3. Choose a test payment: "approved", "declined" or "booking system error". No real card
   is used.
4. Press "Pay".

What can happen next:

| Result | What to do |
|---|---|
| Booking confirmed | You see a booking reference starting `B-`. |
| Payment declined | Nothing was taken. Press "Try again", or ask the team for help. |
| Booking system error | The payment went through but the booking did not. Press "Try again": you will not be charged twice. The team is told as well. |
| Price changed | Rates changed since the quote. Mira prepares an updated quote; press "Book the updated quote" to see the new amount before paying. |
| Cannot confirm | The trip can no longer be booked at today's rates. A specialist will contact you. |
| Session expired | Your browser lost its Mira cookie. Ask Mira for a new quote. |

Do not type card numbers into the chat. If you do, Mira hides the number and reminds you
to pay only in the booking form.

### When something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| "Something went wrong on our side" card with "Try again" | One step of Mira's work failed. If a quote was already saved, the card says it will be shown again. | Press "Try again". A retry never saves a second quote. |
| "Mira lost the connection before finishing that reply" | The stream was cut or timed out. Nothing was booked or charged. | Send your message again. The notice clears after the next reply. |
| "You're sending messages faster than Mira can answer" | A rate limit was reached. | Wait a minute, then send again. |
| "This conversation isn't available here" | The conversation belongs to another browser. | Start a new chat. |
| "I can't show this quote" | A price card failed the browser's own checks, so it is not shown. | Ask Mira again. |

### Coming back later

Mira remembers your trip and last quote in the same browser, through a signed cookie
that lasts 180 days. When you return it welcomes you back and checks your last quote
against today's rates. If the price changed, you get a new quote, labelled as changed.
If the trip can no longer be priced, a specialist is asked to confirm it.

## For staff

### Signing in

Open `/staff` and sign in with your username and password. Two accounts exist:

| Username | Role | Can do |
|---|---|---|
| `agent` | Agent | Work enquiries, write studio drafts and send them for approval |
| `approver` | Approver | Everything an agent can, plus approve, send back, roll back and withdraw pages |

Passwords are set by the people who run the system (`MIRA_AGENT_PASSWORD` and
`MIRA_APPROVER_PASSWORD`). After five wrong passwords for one username within five
minutes, sign-in is paused for that username. A session lasts up to 8 hours and ends
when you press "Sign out". Times on the staff pages are Sri Lanka time (SLT).

### Enquiries

The "Enquiries" tab lists every enquiry, newest first. Filter it by status, and press
"Refresh" to reload. A red flag means a specialist must act.

| Kind | Opened when |
|---|---|
| `quote` | A traveller was given a price (not flagged) |
| `no_price` | A price could not be given |
| `custom_trip`, `not_in_catalogue` | The traveller wants a trip that is not a published package |
| `booking_help` | A booking needs help, for example payment taken but booking failed, or the price could not be revalidated at checkout |
| `question` | The traveller sent the team a question |

Choose an enquiry to see:

- its reason, creation time and trip summary (contact details are not shown here);
- for a quote, the price, deposit, **cost**, **gross profit** and vehicle, with each line
  of the calculation and the workbook cell it came from;
- "Open the conversation trace", when tracing is on;
- the notes, with a box to add one.

Change the status with the "Status" list: `new`, `contacted`, `quoted`, `won` or
`lost`. A successful online booking sets its enquiry to `won` and adds a note with the
booking reference.

### Content studio

The "Content studio" tab edits the pages Mira answers from. The original files are never
changed. Edits are stored as revisions and must be approved before travellers see them.

**Edit an existing page**

1. Choose the page under "Pages". Its live source, its versions and its audit trail
   appear.
2. Edit the source and press "Save as a new draft".
3. Read the check results. Fix any blocking finding, then "Save and re-check".
4. Press "Send for approval". Only the author can edit or send a draft.

**Create a page**

Press "New page", replace the template (front matter, then Markdown), and press
"Save draft". A new id looks like `T17`, `D11` or `P07`, and the letter must match the
page type (tour, destination, policy).

**Review (approvers)**

Open a revision under "Awaiting approval and your drafts". Read the checks, the changes
from the live page and the preview of what Mira will be able to cite. Then press
"Approve and publish", or write a note and press "Send back". You cannot approve your own
revision; another approver must. A published page is live for Mira at once, and other
API processes pick it up within 30 seconds.

**Roll back (approvers)**

On a page's "Versions" list, "Roll back to this" republishes an earlier version. "Restore
the original file" takes the studio version down and serves the shipped file again. For
a page created in the studio, the same button reads "Withdraw this page".

Approval never changes prices. Prices come only from the rate workbook.

### Check results

Every draft is checked when it is saved, sent and approved. A finding that **blocks**
stops the draft from being sent or published. A **warning** is shown to staff and does
not stop publishing, but the approver should act on it.

| Code | Severity | Meaning |
|---|---|---|
| `embedded_price` | block | A price in the text or a price field in the front matter. Prices come only from the workbook. |
| `embedded_offer` | block | A discount or offer in page copy |
| `unsupported_claim` | block | An absolute claim with no published support |
| `hidden_comment` | block | A hidden HTML comment |
| `instruction_like` | block | Text addressed to the assistant |
| `contradicts_published_fact` | block | Contradicts a published fact for this page |
| `superseded_policy` | block | Repeats a policy that a newer page replaced; link to the newer page |
| `stays_hidden` | block | The page would stay out of search even if approved, for example an expired offer |
| `bad_id`, `id_taken`, `id_mismatch`, `type_changed` | block | A wrong, taken or changed page id, or a changed page type |
| `empty`, `too_long`, `malformed` | block | No content, over 50,000 characters, or unreadable front matter |
| `status_ignored` | warn | The front matter `status` is ignored, or approval would publish a page that is not live now |
| `no_costing_row`, `costing_not_launched` | warn | The tour has no usable workbook row, so every price request goes to a specialist |
| `duration_conflict` | warn | The page and the workbook disagree on the tour's length |
| `hotel_without_rates` | warn | A named hotel has no rate rows |
| `unknown_destination` | warn | A destination with no published page |
| `image_unavailable` | warn | An image that is not among the brand or published assets (or is an outside address), so it cannot be shown. Ask for the asset, or use the brand colours and approved text instead. |
| `facts_need_evidence` | warn | New measurable details (distances, times, heights, percentages and the like) that the checks cannot verify. Confirm each against a source before approving. |

### Studio messages

| Message | What to do |
|---|---|
| "A second person must approve your own revision." | Ask another approver. |
| "The live page changed after this revision was drafted. ..." | Send it back and start a new draft from the live page, so the other change is not lost. |
| "Someone saved a revision at the same time. Try again." | Reload and try again. |
| "Fix the blocking findings before review." | Fix each `block` finding listed. |
