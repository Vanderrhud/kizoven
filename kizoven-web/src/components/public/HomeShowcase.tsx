"use client";

import Link from "next/link";
import { useState } from "react";
import { useTranslations } from "next-intl";
import { motion, useReducedMotion } from "motion/react";
import { ArrowRight, ArrowUpRight, ChevronLeft, Scissors, Sparkles, Play, Layers } from "lucide-react";
import styles from "./spatial-home.module.css";

export function HomeShowcase({ appUrl }: { appUrl: string }) {
  const hero = useTranslations("hero");
  const showcase = useTranslations("showcase");
  const nav = useTranslations("nav");
  const reduced = useReducedMotion();
  const [entered, setEntered] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const stations = [
    { title: showcase("video.title"), description: showcase("video.body"), action: showcase("video.cta"), href: "/tools/video-clipper", Icon: Scissors },
    { title: showcase("image.title"), description: showcase("image.body"), action: showcase("image.cta"), href: "/tools/image-upscaler", Icon: Sparkles },
    { title: nav("allTools"), description: showcase("sectionSubtitle"), action: nav("allTools"), href: "/tools", Icon: Layers },
  ];
  const active = selected === null ? null : stations[selected];

  return (
    <div className={styles.home}>
      <section className={styles.hero} aria-labelledby="spatial-heading">
        <div className={styles.architecture} aria-hidden="true">
          <div className={styles.ceiling} />
          <div className={styles.floor} />
          <div className={styles.beam} />
          <motion.div className={styles.monument} animate={{ scale: entered && !reduced ? 1.28 : 1, opacity: entered ? .16 : 1 }} transition={{ duration: reduced ? 0 : 1.1 }}>
            <div className={styles.ringOuter} />
            <div className={styles.ringInner} />
            <div className={styles.core} />
            {Array.from({ length: 32 }, (_, index) => <span key={index} className={styles.segment} style={{ transform: "rotate(" + index * 11.25 + "deg)" }} />)}
          </motion.div>
          <div className={styles.platform} />
        </div>
        <div className={styles.topline}><span><i /> KIZOVEN / CREATOR STUDIO</span><span>01 — 03</span></div>
        <motion.div className={styles.heroCopy} initial={false} animate={{ opacity: entered ? .72 : 1 }} transition={{ duration: .4 }}>
          <p className={styles.kicker}>{hero("eyebrow")}</p>
          <h1 id="spatial-heading">{hero("heading")}</h1>
          <p className={styles.lead}>{hero("body")}</p>
          <div className={styles.actions}>
            <a href={appUrl + "/signup"} className={styles.primary}>{hero("primaryAction")} <ArrowUpRight size={17} /></a>
            <button className={styles.glass} onClick={() => { setEntered(true); document.getElementById("creative-hub")?.scrollIntoView({ behavior: reduced ? "instant" : "smooth" }); }}>{hero("secondaryAction")} <ArrowRight size={17} /></button>
          </div>
        </motion.div>
        <div className={styles.bottomline}><span>VIDEO / IMAGE / WORKSPACE</span><a href="#creative-hub">↓</a><span>CREATIVE ENVIRONMENT</span></div>
      </section>

      <section id="creative-hub" className={styles.hub} aria-labelledby="hub-heading">
        <header className={styles.sectionHead}><p className={styles.kicker}>02 / CREATIVE HUB</p><h2 id="hub-heading">{showcase("sectionTitle")}</h2><p>{showcase("sectionSubtitle")}</p></header>
        <div className={styles.hubScene}>
          <div className={styles.hubCeiling} aria-hidden="true" />
          <div className={styles.hubFloor} aria-hidden="true" />
          <motion.div className={styles.stations} layout={!reduced}>
            {stations.map(({ title, Icon }, index) => (
              <motion.button key={title} className={styles.station} aria-pressed={selected === index} onClick={() => setSelected(index)} animate={{ opacity: selected !== null && selected !== index ? .5 : 1, scale: selected === index && !reduced ? 1.05 : 1 }} transition={{ duration: reduced ? 0 : .45 }}>
                <span className={styles.hotspot}><i /> {title} <ArrowUpRight size={14} /></span>
                <span className={styles.hologram}><Icon size={58} strokeWidth={1} /></span>
                <span className={styles.projector} />
                <span className={styles.pedestal}><span /></span>
                <small>0{index + 1} / {title}</small>
              </motion.button>
            ))}
          </motion.div>
          {active && <motion.aside className={styles.sidePanel} initial={{ opacity: 0, x: reduced ? 0 : 24 }} animate={{ opacity: 1, x: 0 }} transition={{ duration: reduced ? 0 : .3 }}><button className={styles.back} onClick={() => setSelected(null)}><ChevronLeft size={16} /> {nav("allTools")}</button><active.Icon size={32} /><h3>{active.title}</h3><p>{active.description}</p><Link className={styles.primary} href={active.href}>{active.action}<ArrowRight size={16} /></Link></motion.aside>}
        </div>
      </section>

      <section className={styles.tools} aria-label={nav("tools")}>
        <div className={styles.toolCopy}><p className={styles.kicker}>03 / {showcase("video.index")}</p><h2>{showcase("video.title")}</h2><p>{showcase("video.body")}</p><Link href="/tools/video-clipper" className={styles.glass}>{showcase("video.cta")} <ArrowRight size={16} /></Link></div>
        <div className={styles.videoPreview} aria-hidden="true"><div className={styles.previewHeader}><span>{showcase("video.previewBadge")}</span><span>00:42</span></div><div className={styles.videoFrame}><Play size={42}/><div className={styles.captionLine}>{showcase("video.previewSubtitle")}</div></div><div className={styles.timeline}>{Array.from({length: 24}, (_, i) => <span key={i} style={{height: (12 + ((i * 17) % 31)) + "px"}} />)}</div></div>
        <div className={styles.imagePreview}><div><span>{showcase("image.beforeLabel")}</span><div className={styles.imageArt} /></div><div><span>{showcase("image.afterLabel")}</span><div className={styles.imageArt} /></div></div>
        <div className={styles.toolCopy}><p className={styles.kicker}>{showcase("image.index")}</p><h2>{showcase("image.title")}</h2><p>{showcase("image.body")}</p><Link href="/tools/image-upscaler" className={styles.glass}>{showcase("image.cta")} <ArrowRight size={16}/></Link></div>
      </section>
      <section className={styles.final}><h2>{showcase("sectionTitle")}</h2><a className={styles.primary} href={appUrl + "/signup"}>{hero("primaryAction")} <ArrowUpRight size={17}/></a><Link className={styles.glass} href="/pricing">{nav("pricing")}</Link></section>
    </div>
  );
}
