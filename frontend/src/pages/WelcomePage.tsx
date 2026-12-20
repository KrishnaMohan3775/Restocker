import { ArrowRight } from "lucide-react";
import { useNavigate } from "react-router-dom";

import { LogoMark } from "@/components/brand/Logo";
import { BrowserWindow } from "@/components/illustrations/BrowserWindow";
import { AnalyticsScene, DonationScene, ExpiryScene, ShelfScene } from "@/components/illustrations/Scenes";
import { Button } from "@/components/ui/button";
import { OnboardingFrame } from "@/components/layout/OnboardingFrame";

export function WelcomePage() {
  const navigate = useNavigate();
  return (
    <OnboardingFrame>
      <div className="relative mx-auto flex min-h-[calc(100vh-5rem)] w-full max-w-6xl items-center justify-center px-4 pb-10 sm:px-6">
        {/* background panels (decorative) */}
        <BrowserWindow
          url="restocker / analytics"
          className="rs-rise absolute left-[2%] top-[8%] hidden w-[34%] -rotate-3 lg:block"
          style={{ animationDelay: "120ms" }}
        >
          <div className="bg-cyan/60 p-3">
            <AnalyticsScene className="w-full" />
          </div>
        </BrowserWindow>
        <BrowserWindow
          url="restocker / inventory"
          bar="bg-teal"
          className="rs-rise absolute right-[1%] top-[4%] hidden w-[36%] rotate-2 lg:block"
          style={{ animationDelay: "220ms" }}
        >
          <div className="bg-white p-3">
            <ShelfScene className="w-full" />
          </div>
        </BrowserWindow>
        <BrowserWindow
          bar="bg-orange"
          className="rs-rise rs-float absolute bottom-[6%] left-[8%] hidden w-[18%] rotate-6 md:block"
          style={{ animationDelay: "320ms" }}
        >
          <div className="bg-white p-3">
            <DonationScene className="w-full" />
          </div>
        </BrowserWindow>
        <BrowserWindow
          bar="bg-lavender"
          className="rs-rise absolute bottom-[10%] right-[9%] hidden w-[14%] -rotate-6 md:block"
          style={{ animationDelay: "420ms" }}
        >
          <div className="bg-white p-3">
            <ExpiryScene className="w-full" />
          </div>
        </BrowserWindow>

        {/* foreground window */}
        <BrowserWindow url="restocker.app" className="rs-rise relative z-10 w-full max-w-xl" style={{ animationDelay: "40ms" }}>
          <div className="flex flex-col items-center gap-6 bg-white px-6 py-10 text-center sm:px-12 sm:py-12">
            <div className="flex items-end gap-3 lg:hidden" aria-hidden>
              <ShelfScene className="h-20 w-auto" />
              <DonationScene className="h-16 w-auto" />
            </div>
            <LogoMark className="hidden size-14 lg:block" />
            <div>
              <h1 className="text-4xl font-extrabold tracking-[0.14em] text-navy sm:text-5xl">RESTOCKER</h1>
              <p className="mt-3 text-lg font-semibold sm:text-xl">
                <span className="text-[#1F7C83]">Smarter Inventory.</span>{" "}
                <span className="text-[#C2531F]">Less Waste.</span>{" "}
                <span className="text-navy">Better Impact.</span>
              </p>
            </div>
            <p className="max-w-md text-base leading-relaxed text-slate-600">
              A smarter way to manage inventory, predict demand, reduce waste and connect surplus stock with NGOs.
            </p>
            <Button size="lg" variant="navy" className="tracking-widest dark:bg-navy dark:text-white dark:hover:bg-navy/90" onClick={() => navigate("/roles")}>
              GET STARTED <ArrowRight />
            </Button>
          </div>
        </BrowserWindow>
      </div>
    </OnboardingFrame>
  );
}
