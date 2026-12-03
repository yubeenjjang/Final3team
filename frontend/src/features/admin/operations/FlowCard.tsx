import type { LucideIcon } from "lucide-react";
import styles from "./FlowCard.module.css";

type Props = {
  icon: LucideIcon;
  title: string;
  subtitle?: string;
  detail: string;
  status?: string;
  className?: string;
  onClick?: () => void;
};

export function FlowCard({icon: Icon, title, subtitle, detail, status, className = "", onClick}: Props) {
  const content = <>
    <div className={styles.heading}>
      <Icon size={20} className={styles.icon} aria-hidden="true" />
      <span className={styles.title}>{title}</span>
      {subtitle && <span className={styles.subtitle}>{subtitle}</span>}
    </div>
    <div className={styles.description}>
      <span>{detail}</span>
      {status && <span className={styles.status}>{status}</span>}
    </div>
  </>;
  const classes = `${styles.card} ${className}`;
  return onClick ? <button type="button" onClick={onClick} className={classes}>{content}</button> : <section className={classes}>{content}</section>;
}
