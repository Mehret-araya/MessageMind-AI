import { ShieldCheck, UsersRound } from "lucide-react";
import { SectionHeading } from "../components/SectionHeading";
import { UnavailablePanel } from "../components/UnavailablePanel";

export function VipSendersPage() {
  return (
    <>
      <SectionHeading
        eyebrow="IMPORTANT PEOPLE"
        title="VIP senders"
        description="Keep trusted contacts visible without letting VIP status decide priority."
      />
      <div className="surface vip-information">
        <div className="policy-icon"><ShieldCheck size={20} /></div>
        <div>
          <h2>VIP status is context, not urgency</h2>
          <p>
            University, internship, work, and personal contacts can be marked
            important. A VIP sender alone never makes a message urgent.
          </p>
        </div>
      </div>
      <section className="surface vip-list-surface">
        <div className="surface-heading">
          <div><span className="eyebrow">YOUR CONTACTS</span><h2>VIP senders</h2></div>
          <span className="count-unavailable">— contacts</span>
        </div>
        <UnavailablePanel
          title="VIP management isn't connected yet"
          description="The backend has no VIP sender list or management endpoints. This page won't invent or save contacts locally."
        />
      </section>
      <div className="vip-categories">
        <span><UsersRound size={15} /> Categories defined for v1</span>
        <span>Academic</span><span>Internship</span><span>Work</span><span>Personal</span>
      </div>
    </>
  );
}
