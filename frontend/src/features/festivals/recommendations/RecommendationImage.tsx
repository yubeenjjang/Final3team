"use client";
import Image from "next/image";
import { useState } from "react";
import { FestivalImagePlaceholder } from "@/components/FestivalImagePlaceholder";
import styles from "./RecommendationImage.module.css";

export function RecommendationImage({src}:{src:string}) {
  const [portrait,setPortrait] = useState(false);
  const [failed,setFailed] = useState(false);
  if (failed) return <FestivalImagePlaceholder/>;
  return <div className={styles.frame}>
    <Image src={src} alt="" fill unoptimized draggable={false}
      className={`${styles.image} ${portrait ? styles.portrait : styles.landscape}`}
      onLoad={event=>{const image=event.currentTarget; setPortrait(image.naturalHeight > image.naturalWidth);}}
      onError={()=>setFailed(true)} />
  </div>;
}
