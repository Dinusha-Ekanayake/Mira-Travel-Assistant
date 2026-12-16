import { CalendarDays, ReceiptText } from "lucide-react";
import { useId } from "react";

import { formatDate, formatUsd } from "../format";

type Props = {
  quoteId: string;
  tourName: string;
  startDate: string;
  endDate: string;
  travellers: string;
  priceUsd: number;
  depositUsd: number;
  balanceUsd: number;
  balanceDueDate?: string;
  paymentTerms: "full" | "deposit";
  yearInferred: boolean;
  onBook?: () => void;
};

export function PriceBreakdown(props: Props) {
  // The same quote can be shown twice in one conversation, so ids come from React; the
  // quote id itself is on `data-quote-id`.
  const headingId = useId();
  const sameDay = props.startDate === props.endDate;
  return (
    <article className="mira-card mira-price" data-accent="sun" data-quote-id={props.quoteId} aria-labelledby={headingId}>
      <span className="mira-accent-bar" aria-hidden="true" />
      <div className="mira-card-body">
        <p className="mira-meta">
          <ReceiptText size={14} aria-hidden="true" />
          <span>Quote {props.quoteId}</span>
        </p>
        <h3 id={headingId} className="mira-title">{props.tourName}</h3>
        <p className="mira-detail">
          <CalendarDays size={14} aria-hidden="true" />
          <span>
            {sameDay ? formatDate(props.startDate) : `${formatDate(props.startDate)} to ${formatDate(props.endDate)}`}
          </span>
        </p>
        {props.yearInferred ? (
          <p className="mira-note">Please check the year: you didn&apos;t give one, so I used the next one.</p>
        ) : null}
        <p className="mira-detail">{props.travellers}</p>

        <dl className="mira-amounts">
          <div className="mira-amount-total">
            <dt>Total price</dt>
            <dd>{formatUsd(props.priceUsd)}</dd>
          </div>
          {props.paymentTerms === "full" ? (
            <div>
              <dt>Pay now</dt>
              <dd>{formatUsd(props.depositUsd)} (full amount)</dd>
            </div>
          ) : (
            <>
              <div>
                <dt>Deposit to confirm</dt>
                <dd>{formatUsd(props.depositUsd)}</dd>
              </div>
              <div>
                <dt>Balance</dt>
                <dd>
                  {formatUsd(props.balanceUsd)}
                  {props.balanceDueDate ? `, due ${formatDate(props.balanceDueDate)}` : ""}
                </dd>
              </div>
            </>
          )}
        </dl>
        <p className="mira-fine">Price in US dollars for the whole booking, including everything listed in the tour.</p>
        {props.onBook ? (
          <button type="button" className="mira-primary" onClick={props.onBook}>Book this trip</button>
        ) : null}
      </div>
    </article>
  );
}
